import random

import pytest

from extensions import db
from blueprints.games.connect4 import points_for
from services.games.connect4 import engine
from models.games import GameSession


def board(*columns):
    """Build a board from bottom-up column strings, padding to 7 columns."""
    return list(columns) + [""] * (engine.COLS - len(columns))


def start(player_client, level="medium", first="player", **extra):
    resp = player_client.post("/games/connect4/start", data={"level": level, "first": first, **extra})
    assert resp.status_code == 302
    return int(resp.headers["Location"].rstrip("/").split("/")[-1])


def set_board(app, session_id, cols):
    with app.app_context():
        s = db.session.get(GameSession, session_id)
        s.state = {**s.state, "board": cols}
        db.session.commit()


def get_session(app, session_id):
    with app.app_context():
        s = db.session.get(GameSession, session_id)
        return s.status, s.score, dict(s.state), s.moves


# ---------- Engine ----------

def test_win_detection_all_directions():
    horizontal = board("R", "R", "R", "R")
    assert sorted(engine.winning_cells(horizontal, "R")) == [[5, 0], [5, 1], [5, 2], [5, 3]]
    vertical = board("YYYY")
    assert sorted(engine.winning_cells(vertical, "Y")) == [[2, 0], [3, 0], [4, 0], [5, 0]]
    rising = board("R", "YR", "YYR", "YYYR")
    assert sorted(engine.winning_cells(rising, "R")) == [[2, 3], [3, 2], [4, 1], [5, 0]]
    falling = board("YYYR", "YYR", "YR", "R")
    assert sorted(engine.winning_cells(falling, "R")) == [[2, 0], [3, 1], [4, 2], [5, 3]]
    assert engine.winning_cells(board("R", "R", "R", "", "R"), "R") is None
    assert engine.winning_cells(rising, "Y") is None


def test_full_column_rejected_and_draw():
    cols, row = engine.drop(board(), 3, "R")
    assert row == 5
    with pytest.raises(ValueError):
        engine.drop(board("RYRYRY"), 0, "R")
    with pytest.raises(ValueError):
        engine.drop(board(), 7, "R")
    full = ["RYRYRY"] * 7
    assert engine.is_full(full) and engine.legal_moves(full) == []


@pytest.mark.parametrize("level", ["medium", "hard"])
def test_ai_takes_win_and_blocks(level):
    rng = random.Random(0)
    # Yellow has three stacked in column 4; red threatens on the bottom row too: winning beats blocking
    cols = board("R", "R", "R", "", "YYY")
    assert engine.choose_move(cols, "Y", level, rng) == 4
    # Red threatens column 3 on the bottom row; yellow must block
    cols = board("R", "R", "R", "", "", "Y", "Y")
    assert engine.choose_move(cols, "Y", level, rng) == 3
    # Diagonal threat: red needs (row from bottom 3, col 3)
    cols = board("R", "YR", "YYR", "YYR", "R")
    assert engine.choose_move(cols, "Y", level, rng) == 3


def test_easy_ai_is_legal():
    rng = random.Random(1)
    cols = board("RYRYRY", "RYRYRY", "", "RYRYRY", "RYRYRY", "RYRYRY", "RYRYRY")
    assert all(engine.choose_move(cols, "Y", "easy", rng) == 2 for _ in range(5))


def test_points():
    assert points_for("hard", "loss", 5) == 0
    assert points_for("medium", "draw", 21) == 8
    assert points_for("easy", "win", 21) == 10
    assert points_for("hard", "win", 4) > points_for("hard", "win", 10) > 60


# ---------- API ----------

def test_player_move_gets_ai_reply(player_client, app):
    sid = start(player_client)
    data = player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 3}).get_json()
    assert data["player_move"] == {"col": 3, "row": 5, "piece": "R"}
    ai = data["ai_move"]
    assert ai["piece"] == "Y" and data["grid"][ai["row"]][ai["col"]] == "Y"
    assert data["status"] == "in_progress" and data["moves"] == 1
    assert player_client.get(f"/games/connect4/api/{sid}").get_json()["history"] == [data["player_move"], ai]


def test_illegal_moves_rejected(player_client, app):
    sid = start(player_client)
    set_board(app, sid, board("RYRYRY"))
    assert player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 0}).status_code == 400
    assert player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 9}).status_code == 400
    assert player_client.post(f"/games/connect4/api/{sid}/move", json={"column": "3"}).status_code == 400
    assert get_session(app, sid)[3] == 0


def test_computer_first(player_client, app):
    sid = start(player_client, level="easy", first="computer")
    data = player_client.get(f"/games/connect4/api/{sid}").get_json()
    assert len(data["history"]) == 1 and data["history"][0]["piece"] == "Y"


def test_win_finishes_with_points_and_blocks_further_moves(player_client, app):
    sid = start(player_client, level="hard")
    set_board(app, sid, board("R", "R", "R", "", "YY", "Y"))
    data = player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 3}).get_json()
    assert data["status"] == "won" and data["result"] == "win" and data["ai_move"] is None
    assert sorted(data["winner_cells"]) == [[5, 0], [5, 1], [5, 2], [5, 3]]
    assert data["score"] == points_for("hard", "win", 1)
    assert data["record"]["win"] == 1
    resp = player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 4})
    assert resp.status_code == 400


def test_loss_when_ai_wins(player_client, app):
    sid = start(player_client, level="medium")
    # Red can't block both: yellow has three in column 6 and red plays elsewhere
    set_board(app, sid, board("", "", "", "", "", "R", "YYY"))
    data = player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 0}).get_json()
    assert data["status"] == "lost" and data["result"] == "loss" and data["score"] == 0
    assert data["ai_move"]["col"] == 6 and len(data["winner_cells"]) == 4


def test_draw(player_client, app):
    sid = start(player_client, level="medium")
    # Only one cell left; filling it makes no four
    cols = ["RRYYRR", "YYRRYY", "RRYYRR", "YYRRYY", "RRYYRR", "YYRRYY", "RRYYR"]
    assert all(engine.winning_cells(cols, p) is None for p in "RY")
    set_board(app, sid, cols)
    data = player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 6}).get_json()
    assert data["status"] == "lost" and data["result"] == "draw"
    assert data["score"] == points_for("medium", "draw", 1) == 8
    assert data["record"]["draw"] == 1
    assert "Draw · 1 move · 8 pts" in player_client.get("/games/stats").get_data(as_text=True)


def test_resume_and_restart_abandons(player_client, app):
    sid = start(player_client)
    assert start(player_client) == sid
    player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 3})
    new_sid = start(player_client, restart="1")
    assert new_sid != sid
    status, score, state, _ = get_session(app, sid)
    assert status == "lost" and state["result"] == "loss" and state["abandoned"]


def test_pages_render(player_client, app):
    sid = start(player_client)
    player_client.post(f"/games/connect4/api/{sid}/move", json={"column": 3})
    start(player_client, level="easy")
    set_board(app, sid + 1, board("R", "R", "R"))
    player_client.post(f"/games/connect4/api/{sid + 1}/move", json={"column": 3})
    for url in ["/games/connect4/", f"/games/connect4/play/{sid}", "/games/leaderboard?game=connect4",
                "/games/leaderboard?game=connect4&variant=easy", "/games/stats", "/games"]:
        assert player_client.get(url).status_code == 200, url
    assert "1 move · " in player_client.get("/games/stats").get_data(as_text=True)
