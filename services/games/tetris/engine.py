"""Server-side rules for Tetris: seeded piece sequence and plausibility checks for results.

Anti-cheat model (practical, not bullet-proof):
A full input replay is out of scope, so the game itself runs in the browser. The server
issues a fresh random seed and start time each time a run begins, which fixes the 7-bag piece
sequence (mulberry32, mirrored exactly in tetris.js). When the run ends the client submits
{score, lines, level, pieces, duration_ms} and `validate_result` rejects anything that could
not have happened in a legitimate game:

* duration_ms must fit within the wall-clock time since the run began (plus a small grace),
* pieces can't be placed faster than MIN_MS_PER_PIECE each,
* every cleared line needs 10 cells and each piece supplies 4 (lines * 10 <= pieces * 4),
* the level must equal start_level + lines // 10,
* the score can't exceed the theoretical maximum: every line cleared as part of a
  back-to-back Tetris (1200 x level per 4 lines) plus the maximum drop bonus for every piece.

A determined cheater could still forge a plausible result, but blatant tampering is caught.
"""
import secrets
import time

START_LEVELS = (1, 5, 10)
PIECES = "IJLOSTZ"

WIDTH, VISIBLE_ROWS, HIDDEN_ROWS = 10, 20, 2
# Drop points are only awarded for rows below the lowest row the piece has reached, so a piece
# can earn at most 2 points (hard drop) per row of the whole field.
MAX_DROP_POINTS_PER_PIECE = 2 * (VISIBLE_ROWS + HIDDEN_ROWS)
# Best possible clear: a back-to-back Tetris = 800 * 1.5 = 1200 points per 4 lines (x level)
MAX_POINTS_PER_LINE = 1200 // 4
MIN_MS_PER_PIECE = 60
DURATION_GRACE_MS = 5000
MAX_DURATION_MS = 24 * 3600 * 1000
WIN_LINES = 40

FIELDS = ("score", "lines", "level", "pieces", "duration_ms")


def now():
    return time.time()


def new_state(start_level):
    return {"start_level": start_level, "seed": None, "began": None, "runs": 0}


def begin_run(state):
    """Return a new state with a fresh seed and start time (any previous run is abandoned)."""
    return {**state, "seed": secrets.randbits(32), "began": now(), "runs": state.get("runs", 0) + 1}


def _imul(a, b):
    return (a * b) & 0xFFFFFFFF


def mulberry32(seed):
    """Seeded PRNG returning floats in [0, 1); bit-for-bit identical to the JS version."""
    a = seed & 0xFFFFFFFF

    def rng():
        nonlocal a
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = _imul(a ^ (a >> 15), a | 1)
        t ^= (t + _imul(t ^ (t >> 7), t | 61)) & 0xFFFFFFFF
        return (t ^ (t >> 14)) / 4294967296

    return rng


def piece_sequence(seed, count):
    """The first `count` pieces of the 7-bag sequence for `seed` (same algorithm as tetris.js)."""
    rng = mulberry32(seed)
    out = []
    while len(out) < count:
        bag = list(PIECES)
        for i in range(len(bag) - 1, 0, -1):
            j = int(rng() * (i + 1))
            bag[i], bag[j] = bag[j], bag[i]
        out.extend(bag)
    return out[:count]


def level_for(start_level, lines):
    return start_level + lines // 10


def max_score(start_level, lines, pieces):
    """Upper bound on the score: all lines as back-to-back Tetrises plus max drop points."""
    line_points = sum(MAX_POINTS_PER_LINE * level_for(start_level, i) for i in range(lines))
    return line_points + MAX_DROP_POINTS_PER_PIECE * pieces


def parse_result(data):
    """Return a dict of non-negative ints for FIELDS, or None if anything is malformed."""
    if not isinstance(data, dict):
        return None
    result = {}
    for name in FIELDS:
        value = data.get(name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        result[name] = value
    return result


def validate_result(state, result, at=None):
    """Return None if `result` is plausible for this run, else a short reason."""
    if state.get("seed") is None or state.get("began") is None:
        return "Game was never started"
    start_level = state["start_level"]
    score, lines, level, pieces, duration_ms = (result[f] for f in FIELDS)

    elapsed_ms = ((at if at is not None else now()) - state["began"]) * 1000
    if duration_ms > elapsed_ms + DURATION_GRACE_MS or duration_ms > MAX_DURATION_MS:
        return "Duration longer than the game has existed"
    if pieces * MIN_MS_PER_PIECE > duration_ms:
        return "Pieces placed impossibly fast"
    if lines * 10 > pieces * 4:
        return "More lines than the pieces could fill"
    if level != level_for(start_level, lines):
        return "Level does not match lines cleared"
    if score > max_score(start_level, lines, pieces):
        return "Score higher than possible"
    return None
