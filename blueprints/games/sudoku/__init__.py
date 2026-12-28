import random

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession
from services.games import common
from services.games.registry import GameInfo
from services.games.sudoku import engine

GAME_KEY = "sudoku"
MODES = [("daily", "Daily"), ("random", "Unlimited")]
LEVELS = [(d, d.capitalize()) for d in engine.DIFFICULTIES]


def _summary(s):
    total = s.duration if s.duration is not None else s.state.get("elapsed", 0) + s.state.get("penalty", 0)
    hints = s.state.get("hints", 0)
    return f"{common.format_duration(total)} · {hints} hint{'' if hints == 1 else 's'}"


GAME = GameInfo(
    category="Puzzle",
    key=GAME_KEY,
    name="Sudoku",
    description="Fill the grid so every row, column and box has 1 to 9. Easy, medium or hard, daily or unlimited, against the clock.",
    icon="🧮",
    endpoint="sudoku.lobby",
    accent="#4a90d9",
    variants=LEVELS,
    modes=MODES,
    ranking="fastest",
    moves_label="hints",
    win_label="Solved",
    default_variant="medium",
    summary=_summary,
    status_labels={"won": "Solved", "lost": "Gave up"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/sudoku"
)


def _new_state(difficulty, puzzle, solution):
    return {
        "difficulty": difficulty, "puzzle": puzzle, "solution": solution, "grid": puzzle,
        "notes": {}, "elapsed": 0, "penalty": 0, "hints": 0, "checks": 0,
    }


def _public_state(session, **extra):
    s = session.state
    data = {
        "id": session.id,
        "difficulty": s["difficulty"],
        "mode": session.mode,
        "puzzle": s["puzzle"],
        "grid": s["grid"],
        "notes": s["notes"],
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


def _finish_if_solved(session, state):
    if state["grid"] == state["solution"]:
        total = common.ranked_duration(session, state["penalty"])
        session.state = state
        session.finish(won=True, score=engine.points_for(state["difficulty"], total), duration=total)
        return True
    return False


def _clean_notes(notes, grid):
    clean = {}
    for key, digits in (notes or {}).items():
        try:
            i = int(key)
        except (TypeError, ValueError):
            continue
        if 0 <= i < 81 and grid[i] == "0" and isinstance(digits, str):
            d = "".join(sorted({ch for ch in digits if ch in "123456789"}))
            if d:
                clean[str(i)] = d
    return clean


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
        "games/sudoku/lobby.html", game=GAME, levels=LEVELS, daily_status=daily_status, saved=saved, best=best,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    difficulty = request.form.get("difficulty")
    mode = request.form.get("mode", "random")
    if difficulty not in engine.DIFFICULTIES or mode not in dict(MODES):
        abort(400)

    if mode == "daily":
        today = common.today()
        session = common.get_or_create(
            GAME_KEY, difficulty, "daily", today.isoformat(),
            lambda: _new_state(difficulty, *engine.daily(difficulty, today)),
        )
    else:
        session, resumed = common.resume_or_create(
            GAME_KEY, difficulty, "random",
            lambda: _new_state(difficulty, *engine.generate(difficulty, random.Random())),
        )
        if resumed:
            flash("Resumed your saved game.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    return render_template("games/sudoku/play.html", game=GAME, session=session)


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
    if not (isinstance(grid, str) and len(grid) == 81 and grid.isascii() and grid.isdigit()):
        return jsonify(error="Invalid grid"), 400
    if any(p != "0" and g != p for p, g in zip(state["puzzle"], grid)):
        return jsonify(error="Given numbers can't be changed"), 400

    state["grid"] = grid
    notes = data.get("notes", state["notes"])
    if not isinstance(notes, dict):
        return jsonify(error="Invalid notes."), 400
    state["notes"] = _clean_notes(notes, grid)
    common.update_display_elapsed(session, state, data.get("elapsed"))

    solved = _finish_if_solved(session, state)
    if not solved:
        session.state = state
    common.commit()
    full = "0" not in grid
    return jsonify(_public_state(session, full=full, solved=solved))


@bp.route("/api/<int:session_id>/check", methods=["POST"])
@login_required
def api_check(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    state = dict(session.state)
    common.update_display_elapsed(session, state, common.json_object().get("elapsed"))
    wrong = [i for i, (g, s) in enumerate(zip(state["grid"], state["solution"])) if g != "0" and g != s]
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

    candidates = [i for i in range(81) if grid[i] != solution[i]]
    if not candidates:
        return jsonify(error="Nothing left to reveal."), 400
    index = data.get("index")
    if not (isinstance(index, int) and index in candidates):
        index = random.choice(candidates)

    state["grid"] = grid[:index] + solution[index] + grid[index + 1:]
    state["notes"] = {k: v for k, v in state["notes"].items() if k != str(index)}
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
