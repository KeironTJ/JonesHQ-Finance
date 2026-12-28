import pytest

from extensions import db
from services.games.wordle import engine
from models.games import GameSession


from services.games.game2048 import engine as g2048


def board_2048(rows):
    size = len(rows)
    tiles, nid = [], 1
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v:
                tiles.append({"id": nid, "r": r, "c": c, "v": v})
                nid += 1
    return {"size": size, "tiles": tiles, "next_id": nid, "score": 0, "best_tile": 0, "reached": False, "over": False}


def row_values(state, r):
    row = [0] * state["size"]
    for t in state["tiles"]:
        if t["r"] == r and not t.get("new"):
            row[t["c"]] = t["v"]
    return row


@pytest.mark.parametrize("line, expected, points", [
    ([2, 2, 2, 2], [4, 4, 0, 0], 8),
    ([4, 4, 8, 0], [8, 8, 0, 0], 8),  # merged 8 must not merge again in the same move
    ([2, 0, 2, 4], [4, 4, 0, 0], 4),
])
def test_2048_merge_rules(line, expected, points):
    state = board_2048([line, [0] * 4, [0] * 4, [0] * 4])
    assert g2048.move(state, "left") == points
    assert row_values(state, 0) == expected


def test_2048_no_move_returns_none():
    state = board_2048([[2, 4, 0, 0], [0] * 4, [0] * 4, [0] * 4])
    assert g2048.move(state, "left") is None


def test_2048_play_via_api(player_client):
    resp = player_client.post("/games/2048/start", data={"size": 5})
    sid = int(resp.headers["Location"].rstrip("/").split("/")[-1])
    assert player_client.get(f"/games/2048/play/{sid}").status_code == 200
    moved = [player_client.post(f"/games/2048/api/{sid}/move", json={"direction": d}).get_json()
             for d in ("left", "up", "right", "down")]
    assert any(m["moved"] for m in moved)
    assert moved[-1]["size"] == 5
    assert player_client.post(f"/games/2048/api/{sid}/move", json={"direction": "sideways"}).status_code == 400


# ---------------------------------------------------------------- Sudoku
