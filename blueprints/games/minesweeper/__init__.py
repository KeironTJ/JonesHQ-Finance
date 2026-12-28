from datetime import datetime

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession, utcnow
from services.games import common
from services.games.registry import GameInfo
from services.games.minesweeper import engine

GAME_KEY = "minesweeper"
MODES = [("daily", "Daily"), ("random", "Unlimited")]
LEVELS = [(v, v.capitalize()) for v in engine.LEVELS]


def _summary(s):
    st = s.state
    secs = s.duration if s.duration is not None else _elapsed(st)
    if s.status == GameSession.LOST:
        safe = st["rows"] * st["cols"] - st["mine_count"]
        pct = int(100 * len(st.get("revealed", [])) / safe) if safe else 0
        return f"{common.format_duration(secs)} · {pct}% cleared"
    return common.format_duration(secs)


GAME = GameInfo(
    category="Puzzle",
    key=GAME_KEY,
    name="Minesweeper",
    description="Clear the minefield using the numbers as clues. Beginner, intermediate or expert, daily or unlimited, against the clock.",
    icon="💣",
    endpoint="minesweeper.lobby",
    accent="#9aa5b1",
    variants=LEVELS,
    modes=MODES,
    ranking="fastest",
    moves_label="clicks",
    win_label="Cleared",
    default_variant="beginner",
    summary=_summary,
    status_labels={"won": "Cleared", "lost": "Boom"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/minesweeper"
)


def _elapsed(state, now=None):
    """Seconds since the first reveal, measured on the server's clock."""
    if not state.get("start_time"):
        return 0
    start = datetime.fromisoformat(state["start_time"])
    return max(0.0, ((now or utcnow()) - start).total_seconds())


def _public_state(session, **extra):
    s = session.state
    mines = set(s["mines"])
    data = {
        "id": session.id,
        "variant": session.variant,
        "mode": session.mode,
        "rows": s["rows"],
        "cols": s["cols"],
        "mine_count": s["mine_count"],
        "revealed": [[i, engine.number_at(i, s["rows"], s["cols"], mines)] for i in s["revealed"]],
        "flags": s["flags"],
        "started": s["started"],
        "elapsed": session.duration if session.finished and session.duration is not None else _elapsed(s),
        "status": session.status,
        "score": session.score,
        "duration": session.duration,
        "moves": session.moves,
        **extra,
    }
    if session.finished:
        data["mines"] = s["mines"]
        data["wrong_flags"] = engine.wrong_flags(s)
        data["exploded"] = s.get("exploded")
    return data


def _index_or_400(state):
    index = (common.json_object()).get("index")
    if not engine.valid_index(state, index):
        abort(400, description="Invalid cell")
    return index


def _open_cells(session, action):
    """Shared body of reveal and chord: apply `action`, then settle win/loss."""
    if session.finished:
        return jsonify(error="This game is over."), 400
    state = dict(session.state)
    index = _index_or_400(state)
    if action is engine.reveal and not state["started"]:
        state["start_time"] = utcnow().isoformat()
    state, newly, exploded = action(state, index)
    if newly or exploded is not None:
        session.moves += 1
    session.state = state

    if exploded is not None:
        secs = round(_elapsed(state))
        session.finish(won=False, duration=secs)
    elif engine.is_won(state):
        secs = max(1, round(_elapsed(state)))
        session.finish(won=True, score=engine.points_for(session.variant, secs), duration=secs)
    common.commit()
    return jsonify(_public_state(session, newly=newly))


@bp.errorhandler(400)
def _bad_request(e):
    if request.path.startswith(f"{bp.url_prefix}/api/"):
        return jsonify(error=getattr(e, "description", "Bad request")), 400
    return e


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
        "games/minesweeper/lobby.html", game=GAME, levels=LEVELS, sizes=engine.LEVELS,
        daily_status=daily_status, saved=saved, best=best, elapsed=_elapsed,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    variant = request.form.get("variant")
    mode = request.form.get("mode", "random")
    if variant not in engine.LEVELS or mode not in dict(MODES):
        abort(400)

    if mode == "daily":
        today = common.today().isoformat()
        session = common.get_or_create(
            GAME_KEY, variant, "daily", today,
            lambda: engine.new_state(variant, seed=f"minesweeper:{today}:{variant}"),
        )
    else:
        if request.form.get("restart"):
            # Abandoning a board that's under way counts as a loss; untouched boards are simply reused
            for s in common.user_sessions(GAME_KEY).filter_by(
                variant=variant, mode="random", status=GameSession.IN_PROGRESS
            ):
                if s.state.get("started"):
                    s.finish(won=False, duration=round(_elapsed(s.state)))
            common.commit()
        session, resumed = common.resume_or_create(
            GAME_KEY, variant, "random", lambda: engine.new_state(variant),
        )
        if resumed and session.state.get("started"):
            flash("Resumed your saved game.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    return render_template("games/minesweeper/play.html", game=GAME, session=session)


@bp.route("/api/<int:session_id>")
@login_required
def api_state(session_id):
    return jsonify(_public_state(common.get_own_session(GAME_KEY, session_id)))


@bp.route("/api/<int:session_id>/reveal", methods=["POST"])
@login_required
def api_reveal(session_id):
    return _open_cells(common.get_own_session(GAME_KEY, session_id), engine.reveal)


@bp.route("/api/<int:session_id>/chord", methods=["POST"])
@login_required
def api_chord(session_id):
    return _open_cells(common.get_own_session(GAME_KEY, session_id), engine.chord)


@bp.route("/api/<int:session_id>/flag", methods=["POST"])
@login_required
def api_flag(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    index = _index_or_400(session.state)
    state, flagged = engine.toggle_flag(dict(session.state), index)
    if flagged is None:
        return jsonify(error="Revealed cells can't be flagged."), 400
    session.state = state
    common.commit()
    return jsonify(_public_state(session, flagged=flagged, index=index))
