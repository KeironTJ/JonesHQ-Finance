"""Sudoku generation and checking. Boards are 81-character strings, '0' for empty."""
import random
from functools import lru_cache

DIFFICULTIES = {"easy": 40, "medium": 32, "hard": 26}  # target number of given clues
BASE_POINTS = {"easy": 500, "medium": 1000, "hard": 1500}
CHECK_PENALTY = 30
HINT_PENALTY = 60
ALL = 0x3FE  # bits 1..9

ROW = [i // 9 for i in range(81)]
COL = [i % 9 for i in range(81)]
BOX = [(i // 27) * 3 + (i % 9) // 3 for i in range(81)]
PEERS = [
    sorted({j for j in range(81) if j != i and (ROW[j] == ROW[i] or COL[j] == COL[i] or BOX[j] == BOX[i])})
    for i in range(81)
]


def _masks(cells):
    rows, cols, boxes = [0] * 9, [0] * 9, [0] * 9
    for i, v in enumerate(cells):
        if v:
            bit = 1 << v
            rows[ROW[i]] |= bit
            cols[COL[i]] |= bit
            boxes[BOX[i]] |= bit
    return rows, cols, boxes


def _solve(cells, rows, cols, boxes, limit, rng=None):
    """Backtracking with the fewest-candidates heuristic. Returns number of solutions (up to limit).
    When rng is given, fills `cells` with one random solution."""
    best, best_mask, best_count = -1, 0, 10
    for i in range(81):
        if cells[i] == 0:
            mask = ALL & ~(rows[ROW[i]] | cols[COL[i]] | boxes[BOX[i]])
            count = bin(mask).count("1")
            if count < best_count:
                best, best_mask, best_count = i, mask, count
                if count <= 1:
                    break
    if best == -1:
        return 1
    if best_count == 0:
        return 0

    digits = [d for d in range(1, 10) if best_mask & (1 << d)]
    if rng:
        rng.shuffle(digits)
    total = 0
    r, c, b = ROW[best], COL[best], BOX[best]
    for d in digits:
        bit = 1 << d
        cells[best] = d
        rows[r] |= bit; cols[c] |= bit; boxes[b] |= bit
        total += _solve(cells, rows, cols, boxes, limit - total, rng)
        if rng and total:
            return total  # keep the filled-in solution
        rows[r] &= ~bit; cols[c] &= ~bit; boxes[b] &= ~bit
        cells[best] = 0
        if total >= limit:
            break
    return total


def count_solutions(board, limit=2):
    cells = [int(ch) for ch in board]
    return _solve(cells, *_masks(cells), limit)


def generate(difficulty, rng=None):
    """Return (puzzle, solution) strings with a unique solution."""
    rng = rng or random.Random()
    cells = [0] * 81
    _solve(cells, *_masks(cells), 1, rng)
    solution = cells[:]

    target = DIFFICULTIES[difficulty]
    order = list(range(81))
    rng.shuffle(order)
    clues = 81
    for i in order:
        if clues <= target:
            break
        saved = cells[i]
        cells[i] = 0
        if _solve(cells[:], *_masks(cells), 2) == 1:
            clues -= 1
        else:
            cells[i] = saved
    return "".join(map(str, cells)), "".join(map(str, solution))


@lru_cache(maxsize=32)
def daily(difficulty, day):
    return generate(difficulty, random.Random(f"sudoku:{day.isoformat()}:{difficulty}"))


def conflicts(grid):
    """Indices of filled cells that clash with a peer."""
    bad = set()
    for i, ch in enumerate(grid):
        if ch != "0" and any(grid[j] == ch for j in PEERS[i]):
            bad.add(i)
    return sorted(bad)


def points_for(difficulty, total_seconds):
    base = BASE_POINTS[difficulty]
    return max(base // 2, 2 * base - total_seconds)
