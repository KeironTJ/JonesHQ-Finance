"""Deterministic Snake simulation, mirrored exactly by static/snake_engine.js.

The client plays in real time and submits only its direction changes as [tick, dir] pairs.
The server replays them here with the same seeded PRNG to verify the final score.
"""
import secrets
from collections import deque

WIDTH = HEIGHT = 20
# Tick length in milliseconds and score multiplier per speed
SPEEDS = {"slow": (160, 1), "normal": (110, 2), "fast": (70, 3)}
APPLE_POINTS = 10

UP, RIGHT, DOWN, LEFT = 0, 1, 2, 3
DELTAS = [(0, -1), (1, 0), (0, 1), (-1, 0)]

MAX_TICKS = 200_000
MAX_INPUTS = 50_000

_M32 = 0xFFFFFFFF


def _imul(a, b):
    return (a * b) & _M32


def mulberry32(seed):
    """Same 32-bit PRNG as the JS version; returns floats in [0, 1)."""
    a = seed & _M32

    def rng():
        nonlocal a
        a = (a + 0x6D2B79F5) & _M32
        t = _imul(a ^ (a >> 15), a | 1)
        t = ((t + _imul(t ^ (t >> 7), t | 61)) & _M32) ^ t
        return ((t ^ (t >> 14)) & _M32) / 4294967296

    return rng


def new_seed():
    return secrets.randbits(32)


def score_for(apples, speed):
    return apples * APPLE_POINTS * SPEEDS[speed][1]


class Game:
    def __init__(self, seed):
        self.rng = mulberry32(seed)
        self.snake = deque([(10, 10), (9, 10), (8, 10)])  # head first, (x, y)
        self.cells = set(self.snake)
        self.direction = RIGHT
        self.tick = 0
        self.apples = 0
        self.alive = True
        self.full = False
        self.food = self._spawn()

    def _spawn(self):
        free = WIDTH * HEIGHT - len(self.cells)
        if free <= 0:
            return None
        k = int(self.rng() * free)
        for y in range(HEIGHT):
            for x in range(WIDTH):
                if (x, y) in self.cells:
                    continue
                if k == 0:
                    return (x, y)
                k -= 1
        return None

    def turn(self, direction):
        """Change direction unless it is the current one or a 180° reversal."""
        if direction != self.direction and (direction + 2) % 4 != self.direction:
            self.direction = direction
            return True
        return False

    def step(self, direction=None):
        if not self.alive:
            return
        if direction is not None:
            self.turn(direction)
        dx, dy = DELTAS[self.direction]
        hx, hy = self.snake[0]
        head = (hx + dx, hy + dy)
        self.tick += 1
        if not (0 <= head[0] < WIDTH and 0 <= head[1] < HEIGHT):
            self.alive = False
            return
        grow = head == self.food
        if not grow:
            # The tail moves out of the way this tick, so the head may take its place
            self.cells.discard(self.snake.pop())
        if head in self.cells:
            self.alive = False
            return
        self.snake.appendleft(head)
        self.cells.add(head)
        if grow:
            self.apples += 1
            self.food = self._spawn()
            if self.food is None:
                self.alive = False
                self.full = True


def validate_inputs(inputs, ticks):
    """Return a normalised [(tick, dir)] list, or None if the submission is malformed."""
    if not isinstance(ticks, int) or isinstance(ticks, bool) or not 1 <= ticks <= MAX_TICKS:
        return None
    if not isinstance(inputs, list) or len(inputs) > min(MAX_INPUTS, ticks):
        return None
    result, last = [], -1
    for item in inputs:
        if not isinstance(item, list) or len(item) != 2:
            return None
        if any(not isinstance(v, int) or isinstance(v, bool) for v in item):
            return None
        tick, direction = item
        if not last < tick < ticks or direction not in (UP, RIGHT, DOWN, LEFT):
            return None
        result.append((tick, direction))
        last = tick
    return result


def replay(seed, inputs, max_ticks):
    """Run the game with the given direction changes until it ends or max_ticks pass."""
    game = Game(seed)
    i = 0
    while game.alive and game.tick < max_ticks:
        direction = None
        if i < len(inputs) and inputs[i][0] == game.tick:
            direction = inputs[i][1]
            i += 1
        game.step(direction)
    return game
