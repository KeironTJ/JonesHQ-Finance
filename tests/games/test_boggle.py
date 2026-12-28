from datetime import timedelta

import pytest

from extensions import db
from services.games.boggle import engine
from models.games import GameSession, utcnow

# 4×4 board:  c a t s
#             o qu e r
#             d o g x
#             e n i l
BOARD = ["c", "a", "t", "s", "o", "qu", "e", "r", "d", "o", "g", "x", "e", "n", "i", "l"]


def start_game(app, player_client, size="4", mode="random", board=BOARD):
    res = player_client.post("/games/boggle/start", data={"size": size, "mode": mode})
    assert res.status_code == 302
    sid = int(res.headers["Location"].rstrip("/").split("/")[-1])
    if board is not None:
        with app.app_context():
            s = db.session.get(GameSession, sid)
            words = engine.solve(board, 3)
            s.state = {**s.state, "board": board, "total_words": len(words),
                       "total_points": sum(map(engine.points_for, words)), "target": 10}
            db.session.commit()
    return sid


def shift_start(app, sid, seconds):
    with app.app_context():
        s = db.session.get(GameSession, sid)
        s.state = {**s.state, "started": (utcnow() - timedelta(seconds=seconds)).isoformat()}
        db.session.commit()


def word(player_client, sid, w):
    return player_client.post(f"/games/boggle/api/{sid}/word", json={"word": w}).get_json()


def assert_valid_path(path, w):
    assert path and len(set(path)) == len(path)
    assert "".join(BOARD[i] for i in path) == w
    adj = engine.neighbors(4)
    assert all(b in adj[a] for a, b in zip(path, path[1:]))


def test_find_path_adjacency_reuse_and_qu():
    assert engine.find_path(BOARD, "cat") == [0, 1, 2]
    assert engine.find_path(BOARD, "coda") is None          # d isn't adjacent to a
    assert engine.find_path(BOARD, "sac") is None           # s and a aren't neighbours
    assert engine.find_path(BOARD, "tat") is None           # can't reuse the only t
    assert engine.find_path(BOARD, "dodo") is None          # two o's but only one d
    for w in ("doge", "quod", "acquest", "quoined", "region"):
        assert_valid_path(engine.find_path(BOARD, w), w)
    assert len(engine.find_path(BOARD, "quod")) == 3        # "Qu" is one die, two letters
    assert engine.find_path(BOARD, "qod") is None           # a lone "q" never matches the Qu die
    assert engine.find_path(BOARD, "") is None


def test_solver_finds_only_board_words():
    words = engine.solve(BOARD, 3)
    assert {"cat", "cats", "quod", "acquest", "dog"} <= set(words)
    assert "sac" not in words and "cae" not in words
    for w in words:
        assert_valid_path(engine.find_path(BOARD, w), w)
    assert all(3 <= len(w) <= 8 for w in words)
    assert all(len(w) >= 4 for w in engine.solve(BOARD, 4))


@pytest.mark.parametrize("w,pts", [("cat", 1), ("cats", 1), ("tiger", 2), ("tigers", 3),
                                   ("pirates", 5), ("starling", 11), ("quoit", 2)])
def test_scoring_table(w, pts):
    assert engine.points_for(w) == pts


def test_boards_are_seeded_and_rich():
    import datetime
    day = datetime.date(2026, 1, 1)
    for size in (4, 5):
        b = engine.daily_board(size, day)
        assert b == engine.daily_board(size, day) and len(b) == size * size
        assert len(engine.solve(b, engine.MIN_LENGTH[size])) >= engine.MIN_WORDS[size]
    assert engine.daily_board(4, day) != engine.daily_board(4, day + datetime.timedelta(days=1))


def test_word_api_accepts_once_and_rejects_bad_words(app, player_client):
    sid = start_game(app, player_client)
    state = player_client.get(f"/games/boggle/api/{sid}").get_json()
    assert state["board"] == BOARD and "all_words" not in state
    assert 179 <= state["seconds_left"] <= 180

    r = word(player_client, sid, "Cats")
    assert r["ok"] and r["points"] == 1 and r["found"] == ["cats"] and r["score"] == 1
    assert word(player_client, sid, "cats")["code"] == "dup"
    assert word(player_client, sid, "ca")["code"] == "short"
    assert word(player_client, sid, "sac")["code"] == "board"       # letters exist but aren't chained
    assert word(player_client, sid, "zzz")["code"] == "board"
    assert word(player_client, sid, "cae")["code"] == "dict"        # on the board, not a word
    assert word(player_client, sid, "c4t")["code"] == "invalid"
    assert word(player_client, sid, "acquests")["code"] == "board"
    assert word(player_client, sid, "abcdefghi")["code"] == "long"
    r = word(player_client, sid, "quod")
    assert r["ok"] and r["score"] == 2
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert s.state["found"] == ["cats", "quod"] and s.moves == 2 and s.score == 2


def test_deadline_rejects_and_finishes(app, player_client):
    sid = start_game(app, player_client)
    player_client.get(f"/games/boggle/api/{sid}")
    assert word(player_client, sid, "cat")["ok"]
    shift_start(app, sid, engine.GAME_SECONDS + engine.GRACE_SECONDS + 1)
    r = word(player_client, sid, "cats")
    assert not r["ok"] and r["code"] == "time"
    assert r["game"]["status"] == "lost" and "all_words" in r["game"]
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert s.finished and s.score == 1 and s.duration == engine.GAME_SECONDS
    assert word(player_client, sid, "cats")["code"] == "over"


def test_grace_period_and_get_finishes_after_deadline(app, player_client):
    sid = start_game(app, player_client)
    player_client.get(f"/games/boggle/api/{sid}")
    shift_start(app, sid, engine.GAME_SECONDS + 1)
    assert word(player_client, sid, "cat")["ok"]                     # within the 2s grace
    state = player_client.get(f"/games/boggle/api/{sid}").get_json()
    assert state["status"] == "lost" and state["seconds_left"] == 0 and "cat" in state["all_words"]


def test_finish_is_idempotent_and_reveals_words(app, player_client):
    sid = start_game(app, player_client)
    player_client.get(f"/games/boggle/api/{sid}")
    for w in engine.solve(BOARD, 3)[:12]:
        assert word(player_client, sid, w)["ok"]
    first = player_client.post(f"/games/boggle/api/{sid}/finish").get_json()
    assert first["status"] == "won" and first["score"] >= 10
    assert set(first["all_words"]) == set(engine.solve(BOARD, 3))
    second = player_client.post(f"/games/boggle/api/{sid}/finish").get_json()
    assert second["status"] == "won" and second["score"] == first["score"]


def test_daily_shared_board_and_min_length_5x5(app, player_client):
    sid = start_game(app, player_client, size="5", mode="daily", board=None)
    assert start_game(app, player_client, size="5", mode="daily", board=None) == sid
    state = player_client.get(f"/games/boggle/api/{sid}").get_json()
    assert state["size"] == 5 and state["min_len"] == 4 and len(state["board"]) == 25
    assert word(player_client, sid, "abc")["code"] == "short"


def test_unlimited_expired_game_is_not_resumed(app, player_client):
    sid = start_game(app, player_client)
    player_client.get(f"/games/boggle/api/{sid}")
    assert start_game(app, player_client, board=None) == sid
    shift_start(app, sid, engine.GAME_SECONDS + 10)
    new_sid = start_game(app, player_client, board=None)
    assert new_sid != sid


def test_pages_render(app, player_client):
    assert player_client.get("/games/boggle/").status_code == 200
    sid = start_game(app, player_client)
    assert player_client.get(f"/games/boggle/play/{sid}").status_code == 200
    word(player_client, sid, "cat")
    player_client.post(f"/games/boggle/api/{sid}/finish")
    assert player_client.get("/games/boggle/").status_code == 200
    assert player_client.get("/games/leaderboard?game=boggle").status_code == 200
    page = player_client.get("/games/stats")
    assert page.status_code == 200 and b"Boggle" in page.data
    assert player_client.get("/games/boggle/play/9999").status_code == 404
