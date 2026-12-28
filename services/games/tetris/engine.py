"""Server-authoritative Tetris rules, mirrored by static/games/tetris/tetris.js.

The browser renders the game and handles real-time input, but it never reports a score. It
streams the inputs that changed the falling piece as a compact action string, and the server
replays them against its own board, piece queue and hold slot:

    L / R  shift left / right          C / W  rotate clockwise / counter-clockwise
    S      soft-drop one row (scores)  G      gravity step one row (no points)
    H      hold                        D      hard drop (locks)
    K      lock on the ground (lock delay expired)

Every action must be legal from the server's current state (no moving into blocks, no rotation
without a valid SRS kick, no locking a piece in mid-air, one hold per piece), otherwise the run
is rejected. Score, lines, level, piece count and game over are computed only here.
Wall-clock time limits how quickly pieces can be placed.
"""
import secrets
import time

START_LEVELS = (1, 5, 10)
PIECES = "IJLOSTZ"
COLS, ROWS, HIDDEN = 10, 22, 2
QUEUE_SIZE = 5
LINE_POINTS = (0, 100, 300, 500, 800)
WIN_LINES = 40
MIN_MS_PER_PIECE = 60
TIMING_GRACE_MS = 5000
MAX_ACTIONS_PER_BATCH = 20_000
ACTIONS = frozenset("LRCWSGHDK")
EMPTY = "."

SHAPES = {
    "I": ["....", "IIII", "....", "...."],
    "J": ["J..", "JJJ", "..."],
    "L": ["..L", "LLL", "..."],
    "O": [".OO", ".OO", "..."],
    "S": [".SS", "SS.", "..."],
    "T": [".T.", "TTT", "..."],
    "Z": ["ZZ.", ".ZZ", "..."],
}

# SRS wall kicks as (dx, dy) with y pointing up, keyed (from, to) (0=spawn, 1=R, 2=180, 3=L)
KICKS = {
    (0, 1): [(0, 0), (-1, 0), (-1, 1), (0, -2), (-1, -2)],
    (1, 0): [(0, 0), (1, 0), (1, -1), (0, 2), (1, 2)],
    (1, 2): [(0, 0), (1, 0), (1, -1), (0, 2), (1, 2)],
    (2, 1): [(0, 0), (-1, 0), (-1, 1), (0, -2), (-1, -2)],
    (2, 3): [(0, 0), (1, 0), (1, 1), (0, -2), (1, -2)],
    (3, 2): [(0, 0), (-1, 0), (-1, -1), (0, 2), (-1, 2)],
    (3, 0): [(0, 0), (-1, 0), (-1, -1), (0, 2), (-1, 2)],
    (0, 3): [(0, 0), (1, 0), (1, 1), (0, -2), (1, -2)],
}
KICKS_I = {
    (0, 1): [(0, 0), (-2, 0), (1, 0), (-2, -1), (1, 2)],
    (1, 0): [(0, 0), (2, 0), (-1, 0), (2, 1), (-1, -2)],
    (1, 2): [(0, 0), (-1, 0), (2, 0), (-1, 2), (2, -1)],
    (2, 1): [(0, 0), (1, 0), (-2, 0), (1, -2), (-2, 1)],
    (2, 3): [(0, 0), (2, 0), (-1, 0), (2, 1), (-1, -2)],
    (3, 2): [(0, 0), (-2, 0), (1, 0), (-2, -1), (1, 2)],
    (3, 0): [(0, 0), (1, 0), (-2, 0), (1, -2), (-2, 1)],
    (0, 3): [(0, 0), (-1, 0), (2, 0), (-1, 2), (2, -1)],
}


def _rotations():
    out = {}
    for kind, rows in SHAPES.items():
        n = len(rows)
        cells = [(x, y) for y, row in enumerate(rows) for x, ch in enumerate(row) if ch != EMPTY]
        states = [cells]
        for _ in range(3):
            cells = cells if kind == "O" else [(n - 1 - y, x) for x, y in cells]
            states.append(cells)
        out[kind] = states
    return out


ROTATIONS = _rotations()


class IllegalMove(ValueError):
    """An action that could not have happened in a legitimate game."""


def now():
    return time.time()


def _imul(a, b):
    return (a * b) & 0xFFFFFFFF


def _rng_step(a):
    """One mulberry32 step: returns (new_state, float in [0, 1)); bit-identical to tetris.js."""
    a = (a + 0x6D2B79F5) & 0xFFFFFFFF
    t = _imul(a ^ (a >> 15), a | 1)
    t ^= (t + _imul(t ^ (t >> 7), t | 61)) & 0xFFFFFFFF
    return a, (t ^ (t >> 14)) / 4294967296


def _shuffled_bag(a):
    bag = list(PIECES)
    for i in range(len(bag) - 1, 0, -1):
        a, r = _rng_step(a)
        j = int(r * (i + 1))
        bag[i], bag[j] = bag[j], bag[i]
    return a, bag


def piece_sequence(seed, count):
    """The first `count` pieces of the 7-bag sequence for `seed` (same algorithm as tetris.js)."""
    a, out = seed & 0xFFFFFFFF, []
    while len(out) < count:
        a, bag = _shuffled_bag(a)
        out.extend(bag)
    return out[:count]


def level_for(start_level, lines):
    return start_level + lines // 10


def new_state(start_level):
    return {"start_level": start_level, "seed": None, "began": None, "runs": 0}


def begin_run(state):
    """Return a fresh run (new seed, empty board, first piece in play); any previous run is abandoned."""
    seed = secrets.randbits(32)
    run = {
        "start_level": state["start_level"], "runs": state.get("runs", 0) + 1,
        "seed": seed, "began": now(), "batch": 0,
        "rng": seed, "bag": [], "queue": [],
        "board": [EMPTY * COLS] * ROWS, "cur": None, "hold": None, "hold_used": False,
        "score": 0, "lines": 0, "level": state["start_level"], "pieces": 0, "b2b": False, "over": False,
    }
    game = _Game(run)
    game.queue.extend(game.draw() for _ in range(QUEUE_SIZE))
    game.spawn_next()
    return game.dump()


def apply_actions(state, actions, at=None):
    """Replay `actions` on a copy of `state` and return the new state, or raise IllegalMove."""
    if state.get("seed") is None or state.get("began") is None or "board" not in state:
        raise IllegalMove("Game was never started")
    if state.get("over"):
        raise IllegalMove("This run is already over")
    if not isinstance(actions, str) or not actions or len(actions) > MAX_ACTIONS_PER_BATCH:
        raise IllegalMove("Malformed actions")
    game = _Game(state)
    for action in actions:
        if action not in ACTIONS:
            raise IllegalMove("Malformed actions")
        if game.over:
            raise IllegalMove("Actions after game over")
        game.act(action)
    elapsed_ms = ((at if at is not None else now()) - state["began"]) * 1000
    if game.pieces * MIN_MS_PER_PIECE > elapsed_ms + TIMING_GRACE_MS:
        raise IllegalMove("Pieces placed impossibly fast")
    return game.dump()


class _Game:
    def __init__(self, s):
        self.s = s
        self.board = [list(row) for row in s["board"]]
        self.queue = list(s["queue"])
        self.bag = list(s["bag"])
        self.rng = s["rng"]
        self.cur = dict(s["cur"]) if s["cur"] else None
        self.hold = s["hold"]
        self.hold_used = s["hold_used"]
        self.start_level = s["start_level"]
        self.score, self.lines, self.level = s["score"], s["lines"], s["level"]
        self.pieces, self.b2b, self.over = s["pieces"], s["b2b"], s["over"]

    def dump(self):
        return {
            **self.s,
            "board": ["".join(row) for row in self.board], "queue": self.queue, "bag": self.bag,
            "rng": self.rng, "cur": self.cur, "hold": self.hold, "hold_used": self.hold_used,
            "score": self.score, "lines": self.lines, "level": self.level,
            "pieces": self.pieces, "b2b": self.b2b, "over": self.over,
        }

    def draw(self):
        if not self.bag:
            self.rng, self.bag = _shuffled_bag(self.rng)
        return self.bag.pop(0)

    @staticmethod
    def cells(kind, rot, x, y):
        return [(x + cx, y + cy) for cx, cy in ROTATIONS[kind][rot]]

    def collides(self, kind, rot, x, y):
        return any(
            cx < 0 or cx >= COLS or cy >= ROWS or (cy >= 0 and self.board[cy][cx] != EMPTY)
            for cx, cy in self.cells(kind, rot, x, y)
        )

    def fits(self, dx=0, dy=0):
        c = self.cur
        return not self.collides(c["type"], c["rot"], c["x"] + dx, c["y"] + dy)

    def spawn(self, kind):
        self.cur = {"type": kind, "rot": 0, "x": 3, "y": 0, "low": 0}
        if self.collides(kind, 0, 3, 0):
            self.cur = None
            self.over = True
            return False
        if not self.collides(kind, 0, 3, 1):
            self.cur["y"] = self.cur["low"] = 1
        return True

    def spawn_next(self):
        self.hold_used = False
        kind = self.queue.pop(0)
        self.queue.append(self.draw())
        return self.spawn(kind)

    def act(self, action):
        c = self.cur
        if c is None:
            raise IllegalMove("No piece in play")
        if action in "LR":
            dx = -1 if action == "L" else 1
            if not self.fits(dx=dx):
                raise IllegalMove("Moved into a wall or block")
            c["x"] += dx
        elif action in "SG":
            if not self.fits(dy=1):
                raise IllegalMove("Dropped through the stack")
            c["y"] += 1
            if action == "S" and c["y"] > c["low"]:
                self.score += 1
            c["low"] = max(c["low"], c["y"])
        elif action in "CW":
            self.rotate(1 if action == "C" else -1)
        elif action == "H":
            if self.hold_used:
                raise IllegalMove("Held twice for one piece")
            kind = c["type"]
            ok = self.spawn(self.hold) if self.hold else self.spawn_next()
            self.hold = kind
            if ok:
                self.hold_used = True
        elif action == "D":
            while self.fits(dy=1):
                c["y"] += 1
            self.score += 2 * max(0, c["y"] - c["low"])
            self.lock()
        elif action == "K":
            if self.fits(dy=1):
                raise IllegalMove("Locked a piece in mid-air")
            self.lock()

    def rotate(self, direction):
        c = self.cur
        if c["type"] == "O":
            raise IllegalMove("The O piece does not rotate")
        start, end = c["rot"], (c["rot"] + direction) % 4
        for kx, ky in (KICKS_I if c["type"] == "I" else KICKS)[(start, end)]:
            x, y = c["x"] + kx, c["y"] - ky
            if not self.collides(c["type"], end, x, y):
                c.update(x=x, y=y, rot=end, low=max(c["low"], y))
                return
        raise IllegalMove("Rotation has no valid kick")

    def lock(self):
        c = self.cur
        cells = self.cells(c["type"], c["rot"], c["x"], c["y"])
        self.cur = None
        # Lock out: the piece came to rest entirely above the visible field
        if any(y < 0 for _, y in cells) or all(y < HIDDEN for _, y in cells):
            self.over = True
            return
        for x, y in cells:
            self.board[y][x] = c["type"]
        self.pieces += 1
        full = [y for y, row in enumerate(self.board) if EMPTY not in row]
        if full:
            self.score_clear(len(full))
            kept = [row for y, row in enumerate(self.board) if y not in full]
            self.board = [[EMPTY] * COLS for _ in full] + kept
        self.spawn_next()

    def score_clear(self, n):
        points = LINE_POINTS[n] * self.level
        if n == 4:
            if self.b2b:
                points = points * 3 // 2
            self.b2b = True
        else:
            self.b2b = False
        self.score += points
        self.lines += n
        self.level = level_for(self.start_level, self.lines)
