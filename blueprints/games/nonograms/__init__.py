import random

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession
from services.games import common
from services.games.registry import GameInfo
from services.games.nonograms import engine

GAME_KEY = "nonograms"
MODES = [("daily", "Daily"), ("random", "Unlimited")]
SIZES = [(str(n), f"{n}×{n}") for n in engine.SIZES]
CELL_CHARS = set("01x")


def _summary(s):
    total = s.duration if s.duration is not None else s.state.get("elapsed", 0) + s.state.get("penalty", 0)
    hints = s.state.get("hints", 0)
    return f"{common.format_duration(total)} · {hints} hint{'' if hints == 1 else 's'}"


GAME = GameInfo(
    category="Puzzle",
    key=GAME_KEY,
    name="Nonograms",
    description="Paint the hidden picture using the number clues on every row and column. 5×5 to 15×15, daily or unlimited.",
    icon="🖼️",
    endpoint="nonograms.lobby",
    accent="#c06c84",
    variants=SIZES,
    modes=MODES,
    ranking="fastest",
    moves_label="hints",
    win_label="Solved",
    default_variant="10",
    summary=_summary,
    status_labels={"won": "Solved", "lost": "Gave up"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/nonograms"
)


def _new_state(size, solution, rows, cols):
    return {
        "size": size, "solution": solution, "rows": rows, "cols": cols, "grid": "0" * (size * size),
        "locked": {}, "elapsed": 0, "penalty": 0, "hints": 0, "checks": 0,
    }


def _public_state(session, **extra):
    s = session.state
    data = {
        "id": session.id,
        "size": s["size"],
        "mode": session.mode,
        "rows": s["rows"],
        "cols": s["cols"],
        "grid": s["grid"],
        "locked": s["locked"],
        "elapsed": s["elapsed"],
        "penalty": s["penalty"],
        "hints": s["hints"],
        "checks": s["checks"],
        "status": session.status,
        "score": session.score,
        "duration": session.duration,
        **extra,
    }
    if session.finished:
        data["solution"] = s["solution"]
    return data


def _apply_locked(grid, locked):
    """Cells revealed by hints can't be changed."""
    cells = list(grid)
    for key, value in locked.items():
        cells[int(key)] = value
    return "".join(cells)


def _finish_if_solved(session, state):
    if engine.is_solved(state["grid"], state["solution"]):
        total = common.ranked_duration(session, state["penalty"])
        session.state = state
        session.finish(won=True, score=engine.points_for(state["size"], total), duration=total)
        return True
    return False


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    daily_status, saved, best = {}, {}, {}
    if current_user.is_authenticated:
        today = common.today().isoformat()
        for s in common.user_sessions(GAME_KEY).filter_by(mode="daily", puzzle_key=today):
            daily_status[s.variant] = s
        for s in common.user_sessions(GAME_KEY).filter_by(mode="random", status=GameSession.IN_PROGRESS):
            saved[s.variant] = s
        rows = (
            common.user_sessions(GAME_KEY).filter_by(status=GameSession.WON)
            .with_entities(GameSession.variant, func.min(GameSession.duration))
            .group_by(GameSession.variant)
        )
        best = dict(rows.all())
    return render_template(
        "games/nonograms/lobby.html", game=GAME, sizes=SIZES, daily_status=daily_status, saved=saved, best=best,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    variant = request.form.get("size", "")
    mode = request.form.get("mode", "random")
    if variant not in dict(SIZES) or mode not in dict(MODES):
        abort(400)
    size = int(variant)

    if mode == "daily":
        today = common.today()
        session = common.get_or_create(
            GAME_KEY, variant, "daily", today.isoformat(),
            lambda: _new_state(size, *engine.daily(size, today)),
        )
    else:
        session, resumed = common.resume_or_create(
            GAME_KEY, variant, "random",
            lambda: _new_state(size, *engine.generate(size, random.Random())),
        )
        if resumed:
            flash("Resumed your saved puzzle.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    return render_template("games/nonograms/play.html", game=GAME, session=session)


@bp.route("/api/<int:session_id>")
@login_required
def api_state(session_id):
    return jsonify(_public_state(common.get_own_session(GAME_KEY, session_id)))


@bp.route("/api/<int:session_id>/save", methods=["POST"])
@login_required
def api_save(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(_public_state(session))
    data = common.json_object()
    state = dict(session.state)

    grid = data.get("grid", state["grid"])
    if not (isinstance(grid, str) and len(grid) == state["size"] ** 2 and set(grid) <= CELL_CHARS):
        return jsonify(error="Invalid grid"), 400

    state["grid"] = _apply_locked(grid, state["locked"])
    common.update_display_elapsed(session, state, data.get("elapsed"))

    solved = _finish_if_solved(session, state)
    if not solved:
        session.state = state
    common.commit()
    return jsonify(_public_state(session, solved=solved))


@bp.route("/api/<int:session_id>/check", methods=["POST"])
@login_required
def api_check(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    state = dict(session.state)
    common.update_display_elapsed(session, state, common.json_object().get("elapsed"))
    wrong = engine.mistakes(state["grid"], state["solution"])
    state["checks"] += 1
    state["penalty"] += engine.CHECK_PENALTY
    session.state = state
    common.commit()
    return jsonify(_public_state(session, wrong=wrong))


@bp.route("/api/<int:session_id>/hint", methods=["POST"])
@login_required
def api_hint(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    data = common.json_object()
    state = dict(session.state)
    common.update_display_elapsed(session, state, data.get("elapsed"))
    grid, solution = state["grid"], state["solution"]

    # Prefer fixing a mistake or a missing filled cell; fall back to crossing a blank cell
    candidates = [i for i, (g, s) in enumerate(zip(grid, solution)) if (g == "1") != (s == "1") or (g == "x" and s == "1")]
    if not candidates:
        candidates = [i for i, (g, s) in enumerate(zip(grid, solution)) if g == "0" and s == "0"]
    if not candidates:
        return jsonify(error="Nothing left to reveal."), 400
    index = data.get("index")
    if not (isinstance(index, int) and not isinstance(index, bool) and index in candidates):
        index = random.choice(candidates)

    value = "1" if solution[index] == "1" else "x"
    state["grid"] = grid[:index] + value + grid[index + 1:]
    state["locked"] = {**state["locked"], str(index): value}
    state["hints"] += 1
    session.moves = state["hints"]
    state["penalty"] += engine.HINT_PENALTY
    solved = _finish_if_solved(session, state)
    if not solved:
        session.state = state
    common.commit()
    return jsonify(_public_state(session, hint_index=index, solved=solved))


@bp.route("/api/<int:session_id>/forfeit", methods=["POST"])
@login_required
def api_forfeit(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.mode == "daily":
        return jsonify(error="You can't give up on the daily puzzle."), 400
    if not session.finished:
        session.finish(won=False)
        common.commit()
    return jsonify(_public_state(session))
