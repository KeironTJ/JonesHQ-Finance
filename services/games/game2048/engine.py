"""2048 rules. Tiles carry stable ids so the client can animate slides and merges."""
import random

SIZES = (4, 5, 6)
TARGET = 2048
DIRECTIONS = {"up": (-1, 0), "down": (1, 0), "left": (0, -1), "right": (0, 1)}


def new_state(size, rng=random):
    state = {"size": size, "tiles": [], "next_id": 1, "score": 0, "best_tile": 0, "reached": False, "over": False}
    spawn(state, rng)
    spawn(state, rng)
    return state


def _grid(state):
    grid = [[None] * state["size"] for _ in range(state["size"])]
    for t in state["tiles"]:
        grid[t["r"]][t["c"]] = t
    return grid


def spawn(state, rng=random):
    occupied = {(t["r"], t["c"]) for t in state["tiles"]}
    empty = [(r, c) for r in range(state["size"]) for c in range(state["size"]) if (r, c) not in occupied]
    if not empty:
        return None
    r, c = rng.choice(empty)
    tile = {"id": state["next_id"], "r": r, "c": c, "v": 4 if rng.random() < 0.1 else 2, "new": True}
    state["next_id"] += 1
    state["tiles"].append(tile)
    state["best_tile"] = max(state["best_tile"], tile["v"])
    return tile


def can_move(state):
    size = state["size"]
    if len(state["tiles"]) < size * size:
        return True
    grid = _grid(state)
    for r in range(size):
        for c in range(size):
            v = grid[r][c]["v"]
            if (c + 1 < size and grid[r][c + 1]["v"] == v) or (r + 1 < size and grid[r + 1][c]["v"] == v):
                return True
    return False


def move(state, direction, rng=random):
    """Apply a move in place. Returns the points gained, or None if nothing moved.

    Merged tiles get a new id and a `merged_from` list of the two ids they replace;
    the newly spawned tile is flagged `new`.
    """
    dr, dc = DIRECTIONS[direction]
    size = state["size"]
    grid = _grid(state)

    # Walk each line starting from the edge the tiles slide towards
    order = list(range(size - 1, -1, -1)) if (dr == 1 or dc == 1) else list(range(size))
    new_tiles, moved, gained = [], False, 0
    for line in range(size):
        cells = [(i, line) if dc == 0 else (line, i) for i in order]
        target = 0
        last = None
        for r, c in cells:
            tile = grid[r][c]
            if tile is None:
                continue
            if last is not None and last["v"] == tile["v"] and "merged_from" not in last:
                merged = {
                    "id": state["next_id"], "r": last["r"], "c": last["c"], "v": tile["v"] * 2,
                    "merged_from": [last["id"], tile["id"]],
                }
                state["next_id"] += 1
                new_tiles[-1] = merged
                last = merged
                gained += merged["v"]
                state["best_tile"] = max(state["best_tile"], merged["v"])
                moved = True
                continue
            tr, tc = cells[target]
            if (tr, tc) != (r, c):
                moved = True
            last = {"id": tile["id"], "r": tr, "c": tc, "v": tile["v"]}
            new_tiles.append(last)
            target += 1

    if not moved:
        return None
    state["tiles"] = new_tiles
    state["score"] += gained
    spawn(state, rng)
    if state["best_tile"] >= TARGET:
        state["reached"] = True
    if not can_move(state):
        state["over"] = True
    return gained
