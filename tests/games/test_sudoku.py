import pytest

from extensions import db
from services.games.wordle import engine
from models.games import GameSession


from services.games.sudoku import engine as sudoku
from tests.games.helpers import sign_in


def test_sudoku_puzzles_have_unique_solution():
    import random
    for diff, clues in sudoku.DIFFICULTIES.items():
        puzzle, solution = sudoku.generate(diff, random.Random(1))
        assert sudoku.count_solutions(puzzle) == 1
        assert all(p in ("0", s) for p, s in zip(puzzle, solution))
        assert 81 - puzzle.count("0") >= clues


def start_sudoku(client, difficulty="easy", mode="random"):
    resp = client.post("/games/sudoku/start", data={"difficulty": difficulty, "mode": mode})
    return int(resp.headers["Location"].rstrip("/").split("/")[-1])


def test_sudoku_solution_hidden_until_solved(app, client):
    sign_in(client)
    sid = start_sudoku(client)
    state = client.get(f"/games/sudoku/api/{sid}").get_json()
    assert "solution" not in state

    with app.app_context():
        s = db.session.get(GameSession, sid).state
        puzzle, solution = s["puzzle"], s["solution"]

    # Givens can't be overwritten
    i = next(k for k, ch in enumerate(puzzle) if ch != "0")
    bad = puzzle[:i] + str(int(puzzle[i]) % 9 + 1) + puzzle[i + 1:]
    assert client.post(f"/games/sudoku/api/{sid}/save", json={"grid": bad}).status_code == 400

    # A full but wrong grid is reported and doesn't win
    j = puzzle.index("0")
    wrong = solution[:j] + str(int(solution[j]) % 9 + 1) + solution[j + 1:]
    data = client.post(f"/games/sudoku/api/{sid}/save", json={"grid": wrong, "elapsed": 10}).get_json()
    assert data["full"] and not data["solved"] and data["status"] == "in_progress"

    data = client.post(f"/games/sudoku/api/{sid}/save", json={"grid": solution, "elapsed": 3}).get_json()
    assert data["solved"] and data["status"] == "won"
    assert data["solution"] == solution
    assert data["duration"] <= 10 and data["score"] > 0


def test_sudoku_hint_and_check_add_penalties(app, client):
    sign_in(client)
    sid = start_sudoku(client, "medium", "daily")
    data = client.post(f"/games/sudoku/api/{sid}/check", json={}).get_json()
    assert data["wrong"] == [] and data["penalty"] == sudoku.CHECK_PENALTY
    data = client.post(f"/games/sudoku/api/{sid}/hint", json={}).get_json()
    assert data["penalty"] == sudoku.CHECK_PENALTY + sudoku.HINT_PENALTY
    assert data["grid"][data["hint_index"]] != "0"
    # Daily puzzles can't be forfeited
    assert client.post(f"/games/sudoku/api/{sid}/forfeit").status_code == 400


def test_sudoku_rejects_non_object_notes_and_non_ascii_digits(player_client):
    sid = start_sudoku(player_client)
    endpoint = f"/games/sudoku/api/{sid}/save"
    assert player_client.post(endpoint, json={"notes": ["1"]}).status_code == 400
    assert player_client.post(endpoint, json={"grid": "９" * 81}).status_code == 400


def test_new_game_pages_render(client):
    sign_in(client)
    for url in ("/games", "/games/2048/", "/games/sudoku/", "/games/leaderboard?game=game2048", "/games/leaderboard?game=sudoku",
                "/games/stats"):
        assert client.get(url).status_code == 200, url
