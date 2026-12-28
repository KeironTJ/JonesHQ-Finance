import random
from datetime import datetime

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession, utcnow
from services.games import common
from services.games.registry import GameInfo
from services.games.memory import engine

GAME_KEY = "memory"
MODES = [("daily", "Daily"), ("random", "Unlimited")]
SIZES = [("4x4", "4×4 · 8 pairs"), ("4x6", "4×6 · 12 pairs"), ("6x6", "6×6 · 18 pairs")]


def _summary(s):
    return f"{s.moves} move{'' if s.moves == 1 else 's'} · {common.format_duration(s.duration or 0)}"


GAME = GameInfo(
    category="Puzzle",
    key=GAME_KEY,
    name="Memory Match",
    description="Flip cards two at a time and find every matching pair in as few moves and as little time as you can.",
    icon="🃏",
    endpoint="memory.lobby",
    accent="#ff7b54",
    variants=SIZES,
    modes=MODES,
    ranking="best",
    moves_label="moves",
    win_label="Cleared",
    default_variant="4x4",
    summary=_summary,
    status_labels={"won": "Cleared", "lost": "Gave up"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/memory"
)


def _new_state(variant, theme, faces):
    rows, cols = engine.VARIANTS[variant]
    return {
        "rows": rows, "cols": cols, "theme": theme, "faces": faces,
        "matched": [], "open": None, "flips": 0, "first_flip_at": None,
    }


def _elapsed(session, state):
    if session.duration is not None:
        return session.duration
    if not state.get("first_flip_at"):
        return 0
    started = datetime.fromisoformat(state["first_flip_at"])
    return max(0, int((utcnow() - started).total_seconds()))


def _public_state(session, **extra):
    """Only matched cards and the single currently open card are revealed (everything once finished)."""
    s = session.state
    visible = set(range(len(s["faces"]))) if session.finished else set(s["matched"])
    if s["open"] is not None:
        visible.add(s["open"])
    return {
        "id": session.id,
        "rows": s["rows"],
        "cols": s["cols"],
        "theme": s["theme"],
        "pairs": len(s["faces"]) // 2,
        "faces": [f if i in visible else None for i, f in enumerate(s["faces"])],
        "matched": sorted(s["matched"]),
        "open": s["open"],
        "moves": session.moves,
        "started": bool(s["first_flip_at"]),
        "elapsed": _elapsed(session, s),
        "status": session.status,
        "mode": session.mode,
        "score": session.score,
        "duration": session.duration,
        **extra,
    }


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
            .with_entities(GameSession.variant, func.max(GameSession.score))
            .group_by(GameSession.variant)
        )
        best = dict(rows.all())
    return render_template(
        "games/memory/lobby.html", game=GAME, sizes=SIZES, daily_status=daily_status, saved=saved, best=best,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    variant = request.form.get("variant")
    mode = request.form.get("mode", "random")
    if variant not in engine.VARIANTS or mode not in dict(MODES):
        abort(400)

    if mode == "daily":
        today = common.today()
        session = common.get_or_create(
            GAME_KEY, variant, "daily", today.isoformat(),
            lambda: _new_state(variant, *engine.daily(variant, today)),
        )
    else:
        session, resumed = common.resume_or_create(
            GAME_KEY, variant, "random",
            lambda: _new_state(variant, *engine.make_layout(variant, random.Random())),
        )
        if resumed:
            flash("Resumed your saved game.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    return render_template("games/memory/play.html", game=GAME, session=session)


@bp.route("/api/<int:session_id>")
@login_required
def api_state(session_id):
    return jsonify(_public_state(common.get_own_session(GAME_KEY, session_id)))


@bp.route("/api/<int:session_id>/flip", methods=["POST"])
@login_required
def api_flip(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    state = dict(session.state)
    faces = state["faces"]
    index = (common.json_object()).get("index")
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(faces):
        return jsonify(error="Invalid card"), 400
    if index in state["matched"]:
        return jsonify(error="That card is already matched."), 400
    if index == state["open"]:
        return jsonify(error="That card is already open."), 400

    state["flips"] += 1
    if not state["first_flip_at"]:
        state["first_flip_at"] = utcnow().isoformat()

    first = state["open"]
    if first is None:
        state["open"] = index
        flip = {"index": index, "face": faces[index], "result": "open"}
    else:
        session.moves += 1
        state["open"] = None
        if faces[first] == faces[index]:
            state["matched"] = state["matched"] + [first, index]
            result = "match"
        else:
            result = "mismatch"
        # Both faces are returned once so the client can show the pair briefly; mismatches are
        # already closed server-side and won't appear in later responses.
        flip = {"index": index, "face": faces[index], "result": result,
                "pair": [first, index], "pair_faces": [faces[first], faces[index]]}

    session.state = state
    if len(state["matched"]) == len(faces):
        seconds = _elapsed(session, state)
        pairs = len(faces) // 2
        session.finish(won=True, score=engine.score_for(pairs, session.moves, seconds), duration=seconds)
    common.commit()
    return jsonify(_public_state(session, flip=flip))


@bp.route("/api/<int:session_id>/forfeit", methods=["POST"])
@login_required
def api_forfeit(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.mode == "daily":
        return jsonify(error="You can't give up on the daily board."), 400
    if not session.finished:
        session.finish(won=False, duration=_elapsed(session, session.state))
        common.commit()
    return jsonify(_public_state(session))
