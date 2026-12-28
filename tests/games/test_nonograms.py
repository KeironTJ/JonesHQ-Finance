import random
from datetime import date, timedelta

import pytest

from extensions import db
from services.games.nonograms import engine
from models.games import GameSession
from tests.games.helpers import sign_in


def _start(player_client, size="5", mode="random"):
    res = player_client.post("/games/nonograms/start", data={"size": size, "mode": mode})
    assert res.status_code == 302
    return int(res.headers["Location"].rstrip("/").split("/")[-1])


def _solution(app, sid):
    with app.app_context():
        return db.session.get(GameSession, sid).state["solution"]


# ---------- Engine ----------

def test_line_clue_and_solve_line():
    assert engine.line_clue("0110111") == [2, 3]
    assert engine.line_clue("000") == [0]
    # 8 in a 10-line: middle 6 cells must be filled
    assert engine.solve_line([8], [-1] * 10) == [-1, -1] + [1] * 6 + [-1, -1]
    assert engine.solve_line([0], [-1] * 4) == [0] * 4
    assert engine.solve_line([1, 1], [-1, 1, -1]) is None
    assert engine.solve_line([3], [-1, 0, -1, -1, -1]) == [0, 0, 1, 1, 1]


def test_logic_solver_rejects_ambiguous_puzzle():
    # Diagonal 2x2: clues [1],[1] / [1],[1] have two solutions
    assert engine.logic_solve([[1], [1]], [[1], [1]]) is None
    assert engine.logic_solve([[2], [1]], [[2], [1]]) == "1110"


@pytest.mark.parametrize("size", engine.SIZES)
def test_generate_is_line_solvable(size):
    solution, rows, cols = engine.generate(size, random.Random(size))
    assert len(solution) == size * size
    assert (rows, cols) == engine.clues_for(solution, size)
    assert engine.logic_solve(rows, cols) == solution
    assert all(r != [0] for r in rows) and all(c != [0] for c in cols)


def test_daily_is_deterministic():
    assert engine.daily(10, date(2026, 1, 1)) == engine.generate(10, random.Random("nonograms:2026-01-01:10"))


def test_is_solved_ignores_crosses():
    assert engine.is_solved("1x0x", "1000")
    assert not engine.is_solved("1x1x", "1000")
    assert engine.mistakes("1x1x", "1100") == [1, 2]


# ---------- API ----------

def test_full_flow_to_win(app, player_client, monkeypatch):
    sid = _start(player_client)
    state = player_client.get(f"/games/nonograms/api/{sid}").get_json()
    assert "solution" not in state and state["grid"] == "0" * 25
    solution = _solution(app, sid)
    started = db.session.get(GameSession, sid).started_at
    monkeypatch.setattr('services.games.common.utcnow', lambda: started + timedelta(seconds=46))

    partial = solution.replace("1", "0", 1)
    res = player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": partial, "elapsed": 2}).get_json()
    assert res["status"] == "in_progress" and not res["solved"] and "solution" not in res

    grid = solution.replace("0", "x")
    res = player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": grid, "elapsed": 4}).get_json()
    assert res["solved"] and res["status"] == "won"
    assert res["solution"] == solution
    assert res["elapsed"] == 4
    assert res["duration"] == 46
    assert res["score"] == engine.points_for(5, 46)


def test_check_and_hint_hidden_info(app, player_client):
    sid = _start(player_client, "10")
    solution = _solution(app, sid)
    wrong_fill = solution.index("0")
    grid = ["0"] * 100
    grid[wrong_fill] = "1"
    player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": "".join(grid)})

    res = player_client.post(f"/games/nonograms/api/{sid}/check", json={}).get_json()
    assert res["wrong"] == [wrong_fill] and res["penalty"] == engine.CHECK_PENALTY
    assert "solution" not in res

    res = player_client.post(f"/games/nonograms/api/{sid}/hint", json={"index": wrong_fill}).get_json()
    assert res["hint_index"] == wrong_fill and res["grid"][wrong_fill] == "x"
    assert res["locked"] == {str(wrong_fill): "x"}
    assert res["penalty"] == engine.CHECK_PENALTY + engine.HINT_PENALTY
    assert "solution" not in res

    # Hint-locked cells can't be overwritten
    grid[wrong_fill] = "1"
    res = player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": "".join(grid)}).get_json()
    assert res["grid"][wrong_fill] == "x"


@pytest.mark.parametrize("grid", ["0" * 24, "0" * 26, "2" * 25, 123, None])
def test_invalid_grid_rejected(player_client, grid):
    sid = _start(player_client)
    res = player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": grid})
    assert res.status_code == 400


def test_elapsed_clamped_and_bad_start(player_client):
    sid = _start(player_client)
    res = player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": "0" * 25, "elapsed": 99999}).get_json()
    assert res["elapsed"] <= 10
    assert player_client.post("/games/nonograms/start", data={"size": "7", "mode": "random"}).status_code == 400
    assert player_client.post("/games/nonograms/start", data={"size": "5", "mode": "weekly"}).status_code == 400


def test_forfeit_unlimited_only(player_client):
    daily = _start(player_client, "5", "daily")
    assert _start(player_client, "5", "daily") == daily
    assert player_client.post(f"/games/nonograms/api/{daily}/forfeit", json={}).status_code == 400
    sid = _start(player_client)
    res = player_client.post(f"/games/nonograms/api/{sid}/forfeit", json={}).get_json()
    assert res["status"] == "lost" and "solution" in res


def test_other_users_cannot_access(app, player_client):
    sid = _start(player_client)
    other = app.test_client()
    sign_in(other, "other")
    assert other.get(f"/games/nonograms/api/{sid}").status_code == 404


def test_pages_render(app, player_client):
    sid = _start(player_client)
    solution = _solution(app, sid)
    player_client.post(f"/games/nonograms/api/{sid}/save", json={"grid": solution, "elapsed": 5})
    _start(player_client, "10", "daily")
    assert player_client.get("/games/nonograms/").status_code == 200
    assert player_client.get(f"/games/nonograms/play/{sid}").status_code == 200
    assert player_client.get("/games/leaderboard?game=nonograms").status_code == 200
    assert player_client.get("/games/leaderboard?game=nonograms&variant=5&mode=random").status_code == 200
    assert player_client.get("/games/stats").status_code == 200
    assert player_client.get("/games").status_code == 200
    assert app.test_client().get("/games/nonograms/").status_code == 200
