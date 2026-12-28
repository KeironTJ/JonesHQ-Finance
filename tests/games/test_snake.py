import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from extensions import db
from services.games.snake import engine
from models.games import GameSession
from tests.games.helpers import sign_in

ENGINE_JS = Path(__file__).resolve().parents[2] / "static" / "games" / "snake" / "snake_engine.js"


def start_run(client, speed="normal"):
    resp = client.post("/games/snake/start", data={"speed": speed})
    session_id = int(resp.headers["Location"].rstrip("/").split("/")[-1])
    assert client.get(f"/games/snake/play/{session_id}").status_code == 200  # issues the seed
    return session_id


def session_of(app, session_id):
    with app.app_context():
        s = db.session.get(GameSession, session_id)
        db.session.expunge(s)
        return s


def allow_elapsed_time(session_id, ticks):
    session = db.session.get(GameSession, session_id)
    tick_ms, _ = engine.SPEEDS[session.variant]
    session.state = {**session.state, 'issued': time.time() - (ticks + 1) * tick_ms / 1000}
    db.session.commit()


def bot_run(seed, target_apples=3):
    """Steer greedily toward the food, then drive into a wall. Returns (inputs, ticks, apples)."""
    game = engine.Game(seed)
    inputs = []
    while game.alive:
        want = None
        if game.apples < target_apples:
            (hx, hy), (fx, fy) = game.snake[0], game.food
            options = []
            if fx > hx: options.append(engine.RIGHT)
            if fx < hx: options.append(engine.LEFT)
            if fy > hy: options.append(engine.DOWN)
            if fy < hy: options.append(engine.UP)
            options += [engine.UP, engine.RIGHT, engine.DOWN, engine.LEFT]
            for d in options:
                dx, dy = engine.DELTAS[d]
                nxt = (hx + dx, hy + dy)
                if (d + 2) % 4 != game.direction and 0 <= nxt[0] < 20 and 0 <= nxt[1] < 20 and nxt not in game.cells:
                    want = d
                    break
        if want is not None and want != game.direction:
            inputs.append([game.tick, want])
            game.step(want)
        else:
            game.step()
        assert game.tick < 5000
    return inputs, game.tick, game.apples


# ---------- engine ----------

def test_moves_right_and_dies_at_wall():
    game = engine.Game(1)
    assert list(game.snake) == [(10, 10), (9, 10), (8, 10)]
    game.food = (0, 0)  # keep food out of the way
    while game.alive:
        game.step()
    # Head starts at x=10; x=19 is the last cell, so the 10th step leaves the board
    assert game.tick == 10 and game.apples == 0


def test_eating_grows_and_respawns_food():
    game = engine.Game(42)
    game.food = (11, 10)
    game.step()
    assert game.apples == 1
    assert list(game.snake) == [(11, 10), (10, 10), (9, 10), (8, 10)]
    assert game.food not in game.cells
    game.step()
    assert len(game.snake) == 4  # no growth without food


def test_reversal_is_ignored():
    game = engine.Game(1)
    game.food = (0, 0)
    game.step(engine.LEFT)
    assert game.alive and game.direction == engine.RIGHT and game.snake[0] == (11, 10)


def _with_snake(cells, direction):
    game = engine.Game(1)
    game.food = (0, 0)
    game.snake = engine.deque(cells)
    game.cells = set(cells)
    game.direction = direction
    return game


def test_self_collision_kills():
    game = _with_snake([(5, 5), (5, 6), (4, 6), (4, 5), (4, 4)], engine.UP)
    game.step(engine.LEFT)  # (4, 5) is body, not the tail
    assert not game.alive


def test_moving_into_vacating_tail_is_allowed():
    game = _with_snake([(5, 5), (5, 6), (4, 6), (4, 5)], engine.UP)
    game.step(engine.LEFT)
    assert game.alive and game.snake[0] == (4, 5)


def test_replay_is_deterministic():
    inputs, ticks, apples = bot_run(1234, target_apples=5)
    game = engine.replay(1234, inputs, ticks)
    assert not game.alive and game.tick == ticks and game.apples == apples == 5


def test_validate_inputs():
    assert engine.validate_inputs([[0, 1], [3, 2]], 5) == [(0, 1), (3, 2)]
    assert engine.validate_inputs([[3, 2], [3, 1]], 5) is None  # not increasing
    assert engine.validate_inputs([[5, 2]], 5) is None  # tick beyond the run
    assert engine.validate_inputs([[1, 4]], 5) is None  # bad direction
    assert engine.validate_inputs([[1, True]], 5) is None
    assert engine.validate_inputs([], 0) is None
    assert engine.validate_inputs("x", 5) is None


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_js_engine_matches_python():
    script = f"""
    const E = require({json.dumps(str(ENGINE_JS))});
    const out = [];
    for (const seed of [0, 1, 99, 4294967295, 123456789]) {{
      const r = E.mulberry32(seed);
      const g = new E.Game(seed);
      const dirs = [1, 2, 3, 0];
      let t = 0;
      while (g.alive && g.tick < 400) {{ g.step(g.tick % 7 === 0 ? dirs[(t++) % 4] : null); }}
      out.push({{seed, rng: [r(), r(), r()], tick: g.tick, apples: g.apples, food: g.food, snake: g.snake}});
    }}
    console.log(JSON.stringify(out));
    """
    results = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    for r in results:
        rng = engine.mulberry32(r["seed"])
        assert [rng(), rng(), rng()] == r["rng"]
        g = engine.Game(r["seed"])
        t = 0
        while g.alive and g.tick < 400:
            d = None
            if g.tick % 7 == 0:
                d = [1, 2, 3, 0][t % 4]
                t += 1
            g.step(d)
        assert (g.tick, g.apples) == (r["tick"], r["apples"])
        assert [list(p) for p in g.snake] == r["snake"]
        assert (list(g.food) if g.food else None) == r["food"]


# ---------- routes ----------

def test_honest_run_is_scored(app, client, monkeypatch):
    monkeypatch.setattr(engine, 'new_seed', lambda: 1234)
    sign_in(client)
    sid = start_run(client, "fast")
    seed = session_of(app, sid).state["seed"]
    inputs, ticks, apples = bot_run(seed)
    allow_elapsed_time(sid, ticks)
    resp = client.post(f"/games/snake/api/{sid}/finish", json={"inputs": inputs, "ticks": ticks})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["apples"] == apples >= 3  # may grab an extra apple on its way into the wall
    expected = apples * 10 * 3
    assert data["score"] == expected and data["new_best"] and data["best"] == expected
    s = session_of(app, sid)
    assert s.status == GameSession.LOST and s.score == expected and s.moves == apples
    assert s.duration == round(ticks * 70 / 1000)
    # Can't submit twice
    assert client.post(f"/games/snake/api/{sid}/finish", json={"inputs": inputs, "ticks": ticks}).status_code == 400


@pytest.mark.parametrize("tamper", ["ticks", "inputs", "malformed"])
def test_tampered_run_is_rejected(app, client, tamper):
    sign_in(client)
    sid = start_run(client)
    seed = session_of(app, sid).state["seed"]
    inputs, ticks, _ = bot_run(seed)
    allow_elapsed_time(sid, ticks + 50)
    if tamper == "ticks":
        ticks += 50  # claims to have survived longer
    elif tamper == "inputs":
        inputs = inputs[:-1]
    else:
        inputs = [[5, 1], [2, 0]]
    resp = client.post(f"/games/snake/api/{sid}/finish", json={"inputs": inputs, "ticks": ticks})
    assert resp.status_code == 400
    s = session_of(app, sid)
    assert s.finished and s.score == 0 and s.state["rejected"]


def test_impossibly_fast_submission_is_rejected(app, client, monkeypatch):
    monkeypatch.setitem(app.config, "SNAKE_MIN_TIME_RATIO", 1)
    sign_in(client)
    sid = start_run(client, "slow")
    inputs, ticks, _ = bot_run(session_of(app, sid).state["seed"])
    resp = client.post(f"/games/snake/api/{sid}/finish", json={"inputs": inputs, "ticks": ticks})
    assert resp.status_code == 400
    assert session_of(app, sid).state["rejected"] == "too fast"


def test_new_run_abandons_old_and_reload_reseeds(app, client):
    sign_in(client)
    first = start_run(client)
    second = start_run(client, "slow")
    old = session_of(app, first)
    assert old.finished and old.score == 0
    assert not session_of(app, second).finished


def test_other_users_run_is_404(client):
    sign_in(client, "alice")
    sid = start_run(client)
    client.post("/logout")
    sign_in(client, "bob")
    assert client.get(f"/games/snake/play/{sid}").status_code == 404
    assert client.post(f"/games/snake/api/{sid}/finish", json={"inputs": [], "ticks": 5}).status_code == 404


def test_pages_render(app, client):
    sign_in(client)
    sid = start_run(client)
    inputs, ticks, _ = bot_run(session_of(app, sid).state["seed"])
    allow_elapsed_time(sid, ticks)
    client.post(f"/games/snake/api/{sid}/finish", json={"inputs": inputs, "ticks": ticks})
    lobby = client.get("/games/snake/")
    assert lobby.status_code == 200 and b"alice" in lobby.data
    assert client.get(f"/games/snake/play/{sid}").status_code == 200
    board = client.get("/games/leaderboard?game=snake&variant=normal")
    assert board.status_code == 200 and b"alice" in board.data
    assert client.get("/games/stats").status_code == 200
    assert client.get("/games").status_code == 200
