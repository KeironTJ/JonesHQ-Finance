import pytest

from extensions import db
from services.games.minesweeper import engine
from models.games import GameSession
from tests.games.helpers import sign_in


def start(player_client, variant="beginner", mode="random", **extra):
    res = player_client.post("/games/minesweeper/start", data={"variant": variant, "mode": mode, **extra})
    assert res.status_code == 302
    return int(res.headers["Location"].rstrip("/").split("/")[-1])


def hidden(app, sid):
    with app.app_context():
        return db.session.get(GameSession, sid).state


# ---------- Engine ----------

def test_first_reveal_and_neighbours_are_safe():
    for first in (0, 40, 80):
        state, newly, exploded = engine.reveal(engine.new_state("beginner"), first)
        assert exploded is None and state["started"]
        assert len(state["mines"]) == 10
        safe = {first, *engine.neighbours(first, 9, 9)}
        assert not safe & set(state["mines"])
        # First click has no adjacent mines, so it always opens an area
        assert newly[0] == [first, 0] and len(newly) >= len(safe)


def test_daily_seed_is_deterministic():
    a = engine.place_mines(engine.new_state("expert", seed="x"), 0)
    b = engine.place_mines(engine.new_state("expert", seed="x"), 0)
    assert a["mines"] == b["mines"] and len(a["mines"]) == 99


def test_flood_fill_chord_and_flags():
    state = {**engine.new_state("beginner"), "mines": [80], "mine_count": 1, "started": True}
    state, newly, _ = engine.reveal(state, 0)
    assert len(newly) == 80 and engine.is_won(state)

    state = {**engine.new_state("beginner"), "mines": [1, 9], "started": True}
    state, newly, _ = engine.reveal(state, 10)
    assert newly == [[10, 2]]
    state, flagged = engine.toggle_flag(state, 10)
    assert flagged is None  # revealed cells can't be flagged
    # Not enough flags: chord does nothing
    assert engine.chord(state, 10)[1] == []
    state, _ = engine.toggle_flag(state, 1)
    state, _ = engine.toggle_flag(state, 9)
    state, newly, exploded = engine.chord(state, 10)
    assert exploded is None and 0 in dict(newly) and 1 not in dict(newly)
    # A wrong flag makes the chord hit a mine
    state = {**engine.new_state("beginner"), "mines": [1], "started": True, "revealed": [10], "flags": [0]}
    assert engine.chord(state, 10)[2] == 1


def test_points():
    assert engine.points_for("beginner", 10) == 550
    assert engine.points_for("beginner", 10_000) == 100


# ---------- API ----------

def test_full_game_to_win_without_leaking_mines(app, player_client):
    sid = start(player_client)
    api = f"/games/minesweeper/api/{sid}"
    data = player_client.get(api).get_json()
    assert "mines" not in data and data["started"] is False

    data = player_client.post(f"{api}/reveal", json={"index": 40}).get_json()
    assert data["started"] and "mines" not in data
    assert all("mines" not in str(k) for k in data)
    mines = set(hidden(app, sid)["mines"])
    assert len(mines) == 10

    player_client.post(f"{api}/flag", json={"index": min(mines)})
    for i in range(81):
        if i in mines:
            continue
        data = player_client.post(f"{api}/reveal", json={"index": i}).get_json()
        if data["status"] != "in_progress":
            break
    assert data["status"] == "won"
    assert set(data["mines"]) == mines and data["wrong_flags"] == []
    assert data["score"] >= engine.BASE_POINTS["beginner"] // 3 and data["duration"] >= 1

    # Finished games reject further moves
    assert player_client.post(f"{api}/reveal", json={"index": 0}).status_code == 400
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert s.status == "won" and s.moves > 0


def test_hitting_a_mine_loses(app, player_client):
    sid = start(player_client, "intermediate")
    api = f"/games/minesweeper/api/{sid}"
    player_client.post(f"{api}/reveal", json={"index": 0})
    state = hidden(app, sid)
    mine = state["mines"][0]
    safe = next(i for i in range(256) if i not in state["mines"] and i not in state["revealed"])
    player_client.post(f"{api}/flag", json={"index": safe})
    data = player_client.post(f"{api}/reveal", json={"index": mine}).get_json()
    assert data["status"] == "lost" and data["exploded"] == mine
    assert len(data["mines"]) == 40 and data["wrong_flags"] == [safe]
    assert player_client.get("/games/stats").status_code == 200
    assert player_client.get("/games/leaderboard?game=minesweeper&variant=intermediate&mode=random").status_code == 200


def test_invalid_input_rejected(player_client):
    sid = start(player_client)
    api = f"/games/minesweeper/api/{sid}"
    for bad in (-1, 81, "3", None, True, 1.5):
        res = player_client.post(f"{api}/reveal", json={"index": bad})
        assert res.status_code == 400 and "error" in res.get_json()
    assert player_client.post(f"{api}/flag", json={}).status_code == 400
    player_client.post(f"{api}/reveal", json={"index": 40})
    assert player_client.post(f"{api}/flag", json={"index": 40}).status_code == 400
    assert player_client.post("/games/minesweeper/start", data={"variant": "huge", "mode": "random"}).status_code == 400


def test_other_users_cannot_access(app, player_client):
    sid = start(player_client)
    other = app.test_client()
    sign_in(other, "other")
    assert other.get(f"/games/minesweeper/api/{sid}").status_code == 404


def test_daily_and_restart(app, player_client):
    d1 = start(player_client, mode="daily")
    assert start(player_client, mode="daily") == d1
    assert hidden(app, d1)["seed"]

    r1 = start(player_client)
    # Untouched board is reused rather than counted as a loss
    assert start(player_client, restart="1") == r1
    player_client.post(f"/games/minesweeper/api/{r1}/reveal", json={"index": 40})
    r2 = start(player_client, restart="1")
    assert r2 != r1
    with app.app_context():
        assert db.session.get(GameSession, r1).status == "lost"


def test_pages_render(player_client):
    sid = start(player_client, "expert")
    assert player_client.get("/games/minesweeper/").status_code == 200
    page = player_client.get(f"/games/minesweeper/play/{sid}")
    assert page.status_code == 200 and b"minesweeper.js" in page.data
    player_client.post(f"/games/minesweeper/api/{sid}/reveal", json={"index": 0})
    assert "Resume" in player_client.get("/games/minesweeper/").get_data(as_text=True)
    assert player_client.get("/games/leaderboard?game=minesweeper").status_code == 200
    assert player_client.get("/games/stats").status_code == 200
