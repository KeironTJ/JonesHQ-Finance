"""Pure Minesweeper rules. State is a plain dict so it can live in GameSession.state."""
import random
from collections import deque

# variant -> (rows, cols, mines)
LEVELS = {
    "beginner": (9, 9, 10),
    "intermediate": (16, 16, 40),
    "expert": (16, 30, 99),
}
BASE_POINTS = {"beginner": 300, "intermediate": 1000, "expert": 3000}
# Points lost per second taken
TIME_COST = {"beginner": 5, "intermediate": 4, "expert": 3}


def new_state(variant, seed=None):
    rows, cols, mines = LEVELS[variant]
    return {
        "variant": variant, "rows": rows, "cols": cols, "mine_count": mines,
        # Mines are only placed on the first reveal, so they're empty until then
        "mines": [], "revealed": [], "flags": [],
        "started": False, "start_time": None, "exploded": None,
        # Daily boards use a shared seed; unlimited boards use fresh randomness
        "seed": seed,
    }


def valid_index(state, index):
    return isinstance(index, int) and not isinstance(index, bool) and 0 <= index < state["rows"] * state["cols"]


def neighbours(index, rows, cols):
    r, c = divmod(index, cols)
    out = []
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr or dc:
                rr, cc = r + dr, c + dc
                if 0 <= rr < rows and 0 <= cc < cols:
                    out.append(rr * cols + cc)
    return out


def place_mines(state, first):
    """Lay mines avoiding `first` and its neighbours.

    Daily boards shuffle every cell with an RNG seeded from (date, variant) and take the first
    mines that fall outside the safe zone, so everyone gets the same layout apart from the few
    mines displaced by their own first click.
    """
    rows, cols = state["rows"], state["cols"]
    rng = random.Random(state["seed"]) if state.get("seed") else random.Random()
    safe = {first, *neighbours(first, rows, cols)}
    order = list(range(rows * cols))
    rng.shuffle(order)
    mines = [i for i in order if i not in safe][: state["mine_count"]]
    return {**state, "mines": sorted(mines)}


def number_at(index, rows, cols, mines):
    return sum(1 for n in neighbours(index, rows, cols) if n in mines)


def _open(state, starts):
    """Reveal `starts`, flood-filling zeros. Returns (state, newly [[i, n], ...], exploded index or None)."""
    rows, cols = state["rows"], state["cols"]
    mines, flags = set(state["mines"]), set(state["flags"])
    revealed = set(state["revealed"])
    newly, exploded = [], None
    queue = deque()
    for i in starts:
        if i in revealed or i in flags:
            continue
        if i in mines:
            if exploded is None:
                exploded = i
            continue
        revealed.add(i)
        queue.append(i)
        newly.append([i, number_at(i, rows, cols, mines)])
    while queue:
        i = queue.popleft()
        if number_at(i, rows, cols, mines):
            continue
        for n in neighbours(i, rows, cols):
            if n not in revealed and n not in flags and n not in mines:
                revealed.add(n)
                queue.append(n)
                newly.append([n, number_at(n, rows, cols, mines)])
    return {**state, "revealed": sorted(revealed), "exploded": exploded}, newly, exploded


def reveal(state, index):
    if index in state["flags"] or index in state["revealed"]:
        return state, [], None
    if not state["started"]:
        state = {**place_mines(state, index), "started": True}
    return _open(state, [index])


def chord(state, index):
    """Reveal the neighbours of a revealed number once it has exactly that many flags around it."""
    rows, cols = state["rows"], state["cols"]
    if index not in state["revealed"]:
        return state, [], None
    mines, flags = set(state["mines"]), set(state["flags"])
    around = neighbours(index, rows, cols)
    number = number_at(index, rows, cols, mines)
    if number == 0 or sum(1 for n in around if n in flags) != number:
        return state, [], None
    return _open(state, around)


def toggle_flag(state, index):
    """Returns (state, flagged?) or (state, None) when the cell can't be flagged."""
    if index in state["revealed"]:
        return state, None
    flags = set(state["flags"])
    flagged = index not in flags
    if flagged:
        flags.add(index)
    else:
        flags.discard(index)
    return {**state, "flags": sorted(flags)}, flagged


def is_won(state):
    return state["started"] and len(state["revealed"]) == state["rows"] * state["cols"] - state["mine_count"]


def wrong_flags(state):
    mines = set(state["mines"])
    return [f for f in state["flags"] if f not in mines]


def points_for(variant, seconds):
    base = BASE_POINTS[variant]
    return max(base // 3, 2 * base - int(seconds) * TIME_COST[variant])
