import pytest

from extensions import db
from services.games.wordle import engine
from models.games import GameSession
from tests.games.helpers import sign_in


def start(client, length=5, mode="random"):
    resp = client.post("/games/wordle/start", data={"length": length, "mode": mode})
    return int(resp.headers["Location"].rstrip("/").split("/")[-1])


def answer_of(app, session_id):
    with app.app_context():
        return db.session.get(GameSession, session_id).state["answer"]


@pytest.mark.parametrize("answer, guess, expected", [
    ("apple", "apple", ["correct"] * 5),
    # One spare P in the answer, so only the first unmatched P is yellow
    ("apple", "puppy", ["present", "absent", "correct", "absent", "absent"]),
    # Second E is absent because the answer has only one E, already matched green
    ("crane", "eerie", ["absent", "absent", "present", "absent", "correct"]),
])
def test_score_guess_handles_repeated_letters(answer, guess, expected):
    assert engine.score_guess(answer, guess) == expected


def test_dictionary_covers_all_lengths():
    for n in engine.LENGTHS:
        assert engine.answer_words(n), n
        assert all(engine.is_valid_guess(w, n) for w in engine.answer_words(n)[:50])
    assert engine.is_valid_guess("crane", 5)
    assert not engine.is_valid_guess("xqzvk", 5)


def test_daily_answer_is_stable_per_day_and_length():
    from datetime import date
    d = date(2026, 1, 1)
    assert engine.daily_answer(5, d) == engine.daily_answer(5, d)
    assert len(engine.daily_answer(7, d)) == 7


def test_play_requires_login(client):
    resp = client.post("/games/wordle/start", data={"length": 5, "mode": "random"})
    assert resp.status_code == 302 and "next=" in resp.headers["Location"]


def test_rejects_non_words_and_hides_answer(app, client):
    sign_in(client)
    sid = start(client)
    state = client.get(f"/games/wordle/api/{sid}").get_json()
    assert "answer" not in state

    resp = client.post(f"/games/wordle/api/{sid}/guess", json={"guess": "xqzvk"})
    assert resp.status_code == 400 and resp.get_json()["error"] == "Not in word list"
    resp = client.post(f"/games/wordle/api/{sid}/guess", json={"guess": "abc"})
    assert resp.status_code == 400


def test_win_scores_points_and_shows_on_leaderboard(app, client):
    sign_in(client)
    sid = start(client, length=4)
    answer = answer_of(app, sid)

    data = client.post(f"/games/wordle/api/{sid}/guess", json={"guess": answer}).get_json()
    assert data["status"] == "won"
    assert data["score"] == engine.points_for(4, 1)
    assert data["answer"] == answer

    page = client.get("/games/leaderboard?game=wordle&variant=4&mode=random").get_data(as_text=True)
    assert "alice" in page
    assert client.get("/games/stats").status_code == 200


def test_loss_after_max_guesses(app, client):
    sign_in(client)
    sid = start(client, length=5)
    answer = answer_of(app, sid)
    wrong = next(w for w in engine.answer_words(5) if w != answer)
    for _ in range(engine.MAX_GUESSES):
        data = client.post(f"/games/wordle/api/{sid}/guess", json={"guess": wrong}).get_json()
    assert data["status"] == "lost" and data["score"] == 0
    assert client.post(f"/games/wordle/api/{sid}/guess", json={"guess": wrong}).status_code == 400


def test_random_game_resumes_saved_game(client):
    sign_in(client)
    sid = start(client, length=6)
    client.post(f"/games/wordle/api/{sid}/guess", json={"guess": "planet"})
    assert start(client, length=6) == sid
    assert "Resume" in client.get("/games/wordle/").get_data(as_text=True)


def test_daily_is_one_game_per_day(client):
    sign_in(client)
    assert start(client, length=5, mode="daily") == start(client, length=5, mode="daily")


def test_cannot_access_other_users_game(client):
    sign_in(client, "alice")
    sid = start(client)
    client.post("/logout")
    sign_in(client, "bob")
    assert client.get(f"/games/wordle/api/{sid}").status_code == 404
