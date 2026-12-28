"""Nonogram generation and solving.

Grids are row-major strings: solutions use '1' (filled) / '0' (empty); player grids also use
'x' for cells marked as crossed out. Only puzzles that a line-by-line logical solver can finish
are accepted, which guarantees a unique solution reachable without guessing.
"""
import random
from functools import lru_cache

SIZES = (5, 10, 15)
BASE_POINTS = {5: 200, 10: 1000, 15: 2500}
CHECK_PENALTY = 30
HINT_PENALTY = 60
MAX_ATTEMPTS = 5000

UNKNOWN, EMPTY, FILLED = -1, 0, 1


def line_clue(cells):
    """Run lengths of filled cells in a line; [0] for an empty line."""
    runs, count = [], 0
    for c in cells:
        if c in (1, "1"):
            count += 1
        elif count:
            runs.append(count)
            count = 0
    if count:
        runs.append(count)
    return runs or [0]


def clues_for(solution, size):
    rows = [line_clue(solution[r * size:(r + 1) * size]) for r in range(size)]
    cols = [line_clue(solution[c::size]) for c in range(size)]
    return rows, cols


def solve_line(clue, line):
    """Deduce every cell of `line` (values -1/0/1) consistent with `clue`.

    Uses forward/backward reachability DP over (cell, block) positions, O(n·k).
    Returns the refined line, or None if no placement fits.
    """
    blocks = [b for b in clue if b > 0]
    n, k = len(line), len(blocks)
    ext = list(line) + [EMPTY]  # sentinel empty cell so every block is followed by a gap
    m = n + 1
    empties = [0] * (m + 1)  # prefix count of known-empty cells
    for i, v in enumerate(ext):
        empties[i + 1] = empties[i] + (v == EMPTY)

    def fits(s, length):
        end = s + length
        return end < m and empties[end] - empties[s] == 0 and ext[end] != FILLED

    # fwd[i][j]: cells < i are consistent with blocks < j fully placed (each with its gap)
    fwd = [[False] * (k + 1) for _ in range(m + 1)]
    fwd[0][0] = True
    for i in range(m):
        row, can_gap = fwd[i], ext[i] != FILLED
        for j in range(k + 1):
            if not row[j]:
                continue
            if can_gap:
                fwd[i + 1][j] = True
            if j < k and fits(i, blocks[j]):
                fwd[i + blocks[j] + 1][j + 1] = True
    if not fwd[m][k]:
        return None

    # bwd[i][j]: cells >= i can hold blocks >= j
    bwd = [[False] * (k + 1) for _ in range(m + 1)]
    bwd[m][k] = True
    for i in range(m - 1, -1, -1):
        can_gap = ext[i] != FILLED
        for j in range(k + 1):
            ok = can_gap and bwd[i + 1][j]
            if not ok and j < k and fits(i, blocks[j]):
                ok = bwd[i + blocks[j] + 1][j + 1]
            bwd[i][j] = ok

    can_empty = [False] * m
    fill_diff = [0] * (m + 1)
    for i in range(m):
        can_gap = ext[i] != FILLED
        for j in range(k + 1):
            if not fwd[i][j]:
                continue
            if can_gap and bwd[i + 1][j]:
                can_empty[i] = True
            if j < k and fits(i, blocks[j]):
                end = i + blocks[j]
                if bwd[end + 1][j + 1]:
                    fill_diff[i] += 1
                    fill_diff[end] -= 1
                    can_empty[end] = True

    result, running = [], 0
    for i in range(n):
        running += fill_diff[i]
        can_fill = running > 0
        if can_fill and can_empty[i]:
            result.append(UNKNOWN)
        elif can_fill:
            result.append(FILLED)
        elif can_empty[i]:
            result.append(EMPTY)
        else:
            return None
    return result


def logic_solve(rows, cols):
    """Solve by repeated line deductions. Returns the solution string, or None if stuck/contradictory."""
    h, w = len(rows), len(cols)
    grid = [[UNKNOWN] * w for _ in range(h)]
    dirty_rows, dirty_cols = set(range(h)), set(range(w))
    while dirty_rows or dirty_cols:
        for r in sorted(dirty_rows):
            new = solve_line(rows[r], grid[r])
            if new is None:
                return None
            for c in range(w):
                if new[c] != grid[r][c]:
                    grid[r][c] = new[c]
                    dirty_cols.add(c)
        dirty_rows.clear()
        for c in sorted(dirty_cols):
            new = solve_line(cols[c], [grid[r][c] for r in range(h)])
            if new is None:
                return None
            for r in range(h):
                if new[r] != grid[r][c]:
                    grid[r][c] = new[r]
                    dirty_rows.add(r)
        dirty_cols.clear()
    if any(UNKNOWN in row for row in grid):
        return None
    return "".join(str(v) for row in grid for v in row)


def _random_grid(size, rng):
    density = rng.uniform(0.5, 0.6)
    cells = [1 if rng.random() < density else 0 for _ in range(size * size)]
    for r in range(size):
        if not any(cells[r * size:(r + 1) * size]):
            cells[r * size + rng.randrange(size)] = 1
    for c in range(size):
        if not any(cells[c::size]):
            cells[rng.randrange(size) * size + c] = 1
    return "".join(map(str, cells))


def generate(size, rng=None):
    """Return (solution, row_clues, col_clues) for a uniquely line-solvable puzzle."""
    rng = rng or random.Random()
    if size not in SIZES:
        raise ValueError(f"Unsupported size {size}")
    for _ in range(MAX_ATTEMPTS):
        solution = _random_grid(size, rng)
        rows, cols = clues_for(solution, size)
        if logic_solve(rows, cols) == solution:
            return solution, rows, cols
    raise RuntimeError("Could not generate a solvable nonogram")


@lru_cache(maxsize=16)
def daily(size, day):
    return generate(size, random.Random(f"nonograms:{day.isoformat()}:{size}"))


def is_solved(grid, solution):
    """Filled cells must match exactly; crosses count as empty."""
    return len(grid) == len(solution) and all((g == "1") == (s == "1") for g, s in zip(grid, solution))


def mistakes(grid, solution):
    """Filled cells that should be empty and crossed cells that should be filled."""
    return [i for i, (g, s) in enumerate(zip(grid, solution)) if (g == "1" and s == "0") or (g == "x" and s == "1")]


def points_for(size, total_seconds):
    base = BASE_POINTS[size]
    return max(base // 2, 2 * base - total_seconds)
