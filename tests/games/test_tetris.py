import pytest

from extensions import db
from services.games.tetris import engine
from models.games import GameSession
from tests.games.helpers import sign_in


@pytest.fixture
def clock(monkeypatch):
    """Controllable server clock (seconds)."""
    t = {"now": 1_000_000.0}
    monkeypatch.setattr(engine, "now", lambda: t["now"])
    return t


def start(client, level=1):
    res = client.post("/games/tetris/start", data={"level": level})
    assert res.status_code == 302
    return int(res.headers["Location"].rstrip("/").split("/")[-1])


HONEST = {"score": 4250, "lines": 12, "level": 2, "pieces": 40, "duration_ms": 90_000}


# ---------- engine ----------

def test_piece_sequence_is_deterministic_seven_bag():
    seq = engine.piece_sequence(12345, 70)
    assert seq == engine.piece_sequence(12345, 70)
    assert seq != engine.piece_sequence(12346, 70)
    for i in range(0, 70, 7):
        assert sorted(seq[i:i + 7]) == sorted(engine.PIECES)
    # Pinned so the Python and JS implementations can't silently drift apart
    assert "".join(engine.piece_sequence(12345, 14)) == "SITOLJZZLJOTSI"


def test_validate_accepts_honest_result():
    state = {"start_level": 1, "seed": 1, "began": 0.0}
    assert engine.validate_result(state, dict(HONEST), at=100.0) is None
    # Theoretical max (all back-to-back tetrises + max drop points) is still accepted
    maxed = {**HONEST, "score": engine.max_score(1, 12, 40)}
    assert engine.validate_result(state, maxed, at=100.0) is None


@pytest.mark.parametrize("change", [
    {"duration_ms": 200_000},                       # longer than wall time since start
    {"pieces": 2000},                               # faster than MIN_MS_PER_PIECE
    {"lines": 20, "level": 3},                      # 20 lines need 50 pieces, only 40 placed
    {"level": 5},                                   # level inconsistent with lines
    {"score": engine.max_score(1, 12, 40) + 1},     # above theoretical maximum
])
def test_validate_rejects_impossible_results(change):
    state = {"start_level": 1, "seed": 1, "began": 0.0}
    assert engine.validate_result(state, {**HONEST, **change}, at=100.0)


def test_validate_respects_start_level():
    state = {"start_level": 5, "seed": 1, "began": 0.0}
    assert engine.validate_result(state, {**HONEST, "level": 6, "score": 20000}, at=100.0) is None
    assert engine.validate_result(state, {**HONEST, "level": 2}, at=100.0)


@pytest.mark.parametrize("data", [None, [], {}, {**HONEST, "score": -1}, {**HONEST, "lines": "12"}, {**HONEST, "pieces": True}])
def test_parse_result_rejects_malformed(data):
    assert engine.parse_result(data) is None


# ---------- API ----------

def test_honest_game_is_recorded(client, app, clock):
    sign_in(client)
    sid = start(client, 5)
    begin = client.post(f"/games/tetris/api/{sid}/begin").get_json()
    assert begin["start_level"] == 5 and isinstance(begin["seed"], int)

    clock["now"] += 95
    result = {**HONEST, "level": 6, "score": 20000}
    res = client.post(f"/games/tetris/api/{sid}/finish", json=result)
    assert res.status_code == 200
    body = res.get_json()
    assert body["score"] == 20000 and body["new_best"] is True and body["best"] == 20000

    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert (s.status, s.score, s.moves, s.duration) == ("lost", 20000, 12, 90)
        assert s.variant == "5" and s.state["pieces"] == 40

    # Can't submit twice
    assert client.post(f"/games/tetris/api/{sid}/finish", json=result).status_code == 400
    # A finished session starts a fresh game
    assert start(client, 5) != sid


def test_forty_lines_counts_as_win(client, app, clock):
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    clock["now"] += 300
    res = client.post(f"/games/tetris/api/{sid}/finish",
                      json={"score": 30000, "lines": 40, "level": 5, "pieces": 105, "duration_ms": 290_000})
    assert res.status_code == 200 and res.get_json()["status"] == "won"


def test_tampered_result_rejected_and_scored_zero(client, app, clock):
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    clock["now"] += 95
    res = client.post(f"/games/tetris/api/{sid}/finish", json={**HONEST, "score": 9_999_999})
    assert res.status_code == 400
    assert "rejected" in res.get_json()["error"]
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert (s.status, s.score) == ("lost", 0)
        assert s.state["rejected"]


def test_duration_beyond_wall_time_rejected(client, clock):
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    clock["now"] += 10
    assert client.post(f"/games/tetris/api/{sid}/finish", json=HONEST).status_code == 400


def test_begin_resets_clock_and_seed(client, clock):
    sign_in(client)
    sid = start(client)
    first = client.post(f"/games/tetris/api/{sid}/begin").get_json()["seed"]
    clock["now"] += 95
    second = client.post(f"/games/tetris/api/{sid}/begin").get_json()["seed"]
    assert first != second
    # The 95s from the abandoned run no longer count
    assert client.post(f"/games/tetris/api/{sid}/finish", json=HONEST).status_code == 400


def test_finish_without_begin_rejected(client):
    sign_in(client)
    sid = start(client)
    assert client.post(f"/games/tetris/api/{sid}/finish", json={**HONEST, "duration_ms": 1000, "pieces": 5,
                                                                "lines": 0, "level": 1, "score": 0}).status_code == 400


def test_start_validates_level_and_reuses_unfinished(client):
    sign_in(client)
    assert client.post("/games/tetris/start", data={"level": 3}).status_code == 400
    assert start(client, 10) == start(client, 10)


def test_other_users_cannot_access_session(client):
    sign_in(client)
    sid = start(client)
    client.post("/logout")
    sign_in(client, "bob")
    assert client.get(f"/games/tetris/play/{sid}").status_code == 404
    assert client.post(f"/games/tetris/api/{sid}/begin").status_code == 404


def test_pages_render(client, clock):
    sign_in(client)
    sid = start(client, 10)
    page = client.get(f"/games/tetris/play/{sid}")
    assert page.status_code == 200 and b"tetris.js" in page.data
    client.post(f"/games/tetris/api/{sid}/begin")
    clock["now"] += 95
    client.post(f"/games/tetris/api/{sid}/finish", json={**HONEST, "level": 11, "score": 35000})

    lobby = client.get("/games/tetris/")
    assert lobby.status_code == 200 and b"35000" in lobby.data
    assert client.get(f"/games/tetris/play/{sid}").status_code == 200  # finished game shows results
    board = client.get("/games/leaderboard?game=tetris&variant=10")
    assert board.status_code == 200 and b"alice" in board.data and b"35000" in board.data
    assert client.get("/games/stats").status_code == 200
