import pytest

from extensions import db
from models.games import GameSession
from services.games.tetris import engine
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


def stored_state(app, sid):
    with app.app_context():
        return db.session.get(GameSession, sid).state


def run(start_level=1, **changes):
    state = engine.begin_run(engine.new_state(start_level))
    return {**state, **changes}


def with_piece(state, kind, rows=None):
    """Put `kind` in play at its spawn position on a board whose bottom rows are `rows`."""
    board = [engine.EMPTY * engine.COLS] * engine.ROWS
    if rows:
        board = board[:engine.ROWS - len(rows)] + rows
    return {**state, "board": board, "cur": {"type": kind, "rot": 0, "x": 3, "y": 1, "low": 1}}


def later(state, seconds=3600):
    return state["began"] + seconds


# ---------- a legal player ----------

def _shape_penalty(board):
    heights, holes = [], 0
    for x in range(engine.COLS):
        column = [board[y][x] for y in range(engine.ROWS)]
        top = next((y for y, cell in enumerate(column) if cell != engine.EMPTY), engine.ROWS)
        heights.append(engine.ROWS - top)
        holes += sum(cell == engine.EMPTY for cell in column[top:])
    bumpiness = sum(abs(a - b) for a, b in zip(heights, heights[1:]))
    return 0.51 * sum(heights) + 0.36 * holes * 2 + 0.18 * bumpiness


def best_placement(state):
    """Greedy bot: the legal rotate/shift/hard-drop for the current piece with the best board."""
    best = None
    for turns in ("", "C", "CC", "W"):
        for shift in range(-5, 6):
            actions = turns + ("L" * -shift if shift < 0 else "R" * shift) + "D"
            try:
                new = engine.apply_actions(state, actions, at=later(state))
            except engine.IllegalMove:
                continue
            value = float("-inf") if new["over"] else 0.76 * (new["lines"] - state["lines"]) * 10 - _shape_penalty(new["board"])
            if best is None or value > best[0]:
                best = (value, actions, new)
    return best[1], best[2]


def play_via_api(client, sid, clock, *, pieces=None, until_lines=None):
    """Play legal moves through the API, one batch per piece. Returns the last response JSON."""
    begin = client.post(f"/games/tetris/api/{sid}/begin")
    assert begin.status_code == 200
    seq, body = 0, None
    while True:
        with client.application.app_context():
            state = db.session.get(GameSession, sid).state
        actions, _ = best_placement(state)
        clock["now"] += 1
        res = client.post(f"/games/tetris/api/{sid}/moves", json={"seq": seq, "actions": actions})
        assert res.status_code == 200, res.get_json()
        body, seq = res.get_json(), seq + 1
        if body["over"] or (pieces and body["pieces"] >= pieces) or (until_lines and body["lines"] >= until_lines):
            return body


# ---------- engine ----------

def test_piece_sequence_is_deterministic_seven_bag():
    seq = engine.piece_sequence(12345, 70)
    assert seq == engine.piece_sequence(12345, 70)
    assert seq != engine.piece_sequence(12346, 70)
    for i in range(0, 70, 7):
        assert sorted(seq[i:i + 7]) == sorted(engine.PIECES)
    # Pinned so the Python and JS implementations can't silently drift apart
    assert "".join(engine.piece_sequence(12345, 14)) == "SITOLJZZLJOTSI"


def test_begin_run_puts_the_seeded_sequence_in_play():
    state = run(5)
    sequence = engine.piece_sequence(state["seed"], 6)
    assert state["cur"]["type"] == sequence[0] and state["queue"] == sequence[1:]
    assert (state["score"], state["lines"], state["level"], state["pieces"]) == (0, 0, 5, 0)
    # Pieces keep following the seed after the first bag is used up
    for _ in range(9):
        state = engine.apply_actions(state, "D", at=later(state))
    assert state["queue"] == engine.piece_sequence(state["seed"], 15)[10:]


def test_hard_drop_line_clear_and_level_are_scored_by_the_server():
    state = with_piece(run(lines=9), "I", rows=["XXXXXX...."])
    state = engine.apply_actions(state, "RRRD", at=later(state))
    # Single at level 1 (100) + 2 points per row hard-dropped from y=1 to y=20
    assert state["score"] == 100 + 2 * 19
    assert (state["lines"], state["level"], state["pieces"]) == (10, 2, 1)
    assert state["board"][-1] == engine.EMPTY * engine.COLS


def test_back_to_back_tetris_bonus():
    rows = ["XXXXXXXXX."] * 4
    state = with_piece(run(b2b=True), "I", rows=rows)
    state = engine.apply_actions(state, "CRRRR" + "S" * 17 + "K", at=later(state))
    assert state["lines"] == 4
    assert state["score"] == 1200 + 17


@pytest.mark.parametrize("actions, reason", [
    ("LLLLLLLL", "wall"),          # shifting through the wall
    ("K", "mid-air"),              # locking a piece that is still falling
    ("HH", "twice"),               # holding twice for one piece
    ("RRRD?", "Malformed"),        # unknown action code
    ("", "Malformed"),
])
def test_illegal_inputs_are_rejected(actions, reason):
    state = with_piece(run(), "T")
    with pytest.raises(engine.IllegalMove, match=reason):
        engine.apply_actions(state, actions, at=later(state))


def test_o_piece_cannot_rotate_and_blocked_drops_are_rejected():
    o_piece = with_piece(run(), "O")
    with pytest.raises(engine.IllegalMove):
        engine.apply_actions(o_piece, "C", at=later(o_piece))
    resting = with_piece(run(), "T", rows=["XXXXXXXXX."] * 19)
    with pytest.raises(engine.IllegalMove, match="stack"):
        engine.apply_actions(resting, "SS", at=later(resting))


def test_placing_pieces_faster_than_wall_clock_is_rejected(monkeypatch):
    monkeypatch.setattr(engine, "TIMING_GRACE_MS", 0)
    state = run()
    state = engine.apply_actions(state, "LLLD", at=state["began"] + 0.1)
    with pytest.raises(engine.IllegalMove, match="fast"):
        engine.apply_actions(state, "RRRD", at=state["began"] + 0.1)


def test_top_out_ends_the_run_and_rejects_further_input():
    state = run()
    while not state["over"]:
        state = engine.apply_actions(state, "D", at=later(state))
    assert state["cur"] is None
    with pytest.raises(engine.IllegalMove, match="over"):
        engine.apply_actions(state, "D", at=later(state))


# ---------- API ----------

def test_legal_game_is_scored_from_server_replay(client, app, clock):
    sign_in(client)
    sid = start(client, 5)
    body = play_via_api(client, sid, clock, until_lines=12)
    state = stored_state(app, sid)
    assert body["lines"] >= 12 and body["score"] == state["score"] > 0
    assert body["level"] == 5 + body["lines"] // 10 == state["level"]

    # The finish endpoint takes no client numbers: a forged score is ignored
    res = client.post(f"/games/tetris/api/{sid}/finish", json={"score": 9_999_999, "lines": 99})
    assert res.status_code == 200
    assert res.get_json()["score"] == state["score"] and res.get_json()["new_best"] is True
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert (s.status, s.score, s.moves) == ("lost", state["score"], state["lines"])
        assert s.duration == round(clock["now"] - state["began"])
    assert client.post(f"/games/tetris/api/{sid}/finish").status_code == 400
    assert start(client, 5) != sid


def test_server_detects_top_out_and_records_result(client, app, clock):
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    seq = 0
    while True:
        clock["now"] += 1
        res = client.post(f"/games/tetris/api/{sid}/moves", json={"seq": seq, "actions": "D"})
        assert res.status_code == 200
        seq += 1
        if res.get_json()["over"]:
            break
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert s.status == "lost" and s.score == s.state["score"] > 0
    assert client.post(f"/games/tetris/api/{sid}/moves", json={"seq": seq, "actions": "D"}).status_code == 400


def test_forty_lines_counts_as_win(client, clock):
    sign_in(client)
    sid = start(client)
    play_via_api(client, sid, clock, until_lines=engine.WIN_LINES)
    res = client.post(f"/games/tetris/api/{sid}/finish")
    assert res.status_code == 200 and res.get_json()["status"] == "won"


def test_forged_input_rejects_the_run_with_zero_score(client, app, clock):
    sign_in(client)
    sid = start(client)
    play_via_api(client, sid, clock, pieces=3)
    clock["now"] += 1
    # Locking the new piece where it spawned (mid-air) is impossible
    res = client.post(f"/games/tetris/api/{sid}/moves", json={"seq": 3, "actions": "K"})
    assert res.status_code == 400 and "rejected" in res.get_json()["error"]
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert (s.status, s.score) == ("lost", 0) and s.state["rejected"]


@pytest.mark.parametrize("payload", [
    {"seq": 0, "actions": "D", "score": 50_000, "lines": 40},   # client numbers are ignored
    {"seq": 0, "actions": "D", "board": ["XXXXXXXXXX"] * 22},   # as is a client board
])
def test_client_state_in_moves_payload_is_ignored(client, app, clock, payload):
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    expected = engine.apply_actions(stored_state(app, sid), "D", at=clock["now"])
    res = client.post(f"/games/tetris/api/{sid}/moves", json=payload)
    assert res.status_code == 200
    assert res.get_json()["score"] == expected["score"] and res.get_json()["lines"] == 0
    assert stored_state(app, sid)["board"] == expected["board"]


def test_impossibly_fast_play_is_rejected(client, app, clock, monkeypatch):
    monkeypatch.setattr(engine, "TIMING_GRACE_MS", 0)
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    res = client.post(f"/games/tetris/api/{sid}/moves", json={"seq": 0, "actions": "LLLDRRRD"})
    assert res.status_code == 400 and "fast" in res.get_json()["error"]
    assert stored_state(app, sid)["rejected"]


def test_out_of_order_batch_is_refused_without_ending_the_run(client, app, clock):
    sign_in(client)
    sid = start(client)
    client.post(f"/games/tetris/api/{sid}/begin")
    clock["now"] += 1
    assert client.post(f"/games/tetris/api/{sid}/moves", json={"seq": 0, "actions": "D"}).status_code == 200
    assert client.post(f"/games/tetris/api/{sid}/moves", json={"seq": 0, "actions": "D"}).status_code == 409
    state = stored_state(app, sid)
    assert state["pieces"] == 1 and "rejected" not in state


def test_moves_without_begin_rejected(client):
    sign_in(client)
    sid = start(client)
    assert client.post(f"/games/tetris/api/{sid}/moves", json={"seq": None, "actions": "D"}).status_code == 400
    assert client.post(f"/games/tetris/api/{sid}/finish").status_code == 400


def test_begin_resets_the_board(client, app, clock):
    sign_in(client)
    sid = start(client)
    first = client.post(f"/games/tetris/api/{sid}/begin").get_json()["seed"]
    clock["now"] += 1
    client.post(f"/games/tetris/api/{sid}/moves", json={"seq": 0, "actions": "D"})
    second = client.post(f"/games/tetris/api/{sid}/begin").get_json()["seed"]
    state = stored_state(app, sid)
    assert first != second and state["seed"] == second
    assert (state["pieces"], state["batch"], state["score"]) == (0, 0, 0)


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
    assert client.post(f"/games/tetris/api/{sid}/moves", json={"seq": 0, "actions": "D"}).status_code == 404


def test_pages_render(client, app, clock):
    sign_in(client)
    sid = start(client, 10)
    page = client.get(f"/games/tetris/play/{sid}")
    assert page.status_code == 200 and b"tetris.js" in page.data and b"/moves" in page.data
    play_via_api(client, sid, clock, pieces=5)
    score = client.post(f"/games/tetris/api/{sid}/finish").get_json()["score"]
    assert score > 0

    lobby = client.get("/games/tetris/")
    assert lobby.status_code == 200 and str(score).encode() in lobby.data
    assert client.get(f"/games/tetris/play/{sid}").status_code == 200  # finished game shows results
    board = client.get("/games/leaderboard?game=tetris&variant=10")
    assert board.status_code == 200 and b"alice" in board.data and str(score).encode() in board.data
    assert client.get("/games/stats").status_code == 200
