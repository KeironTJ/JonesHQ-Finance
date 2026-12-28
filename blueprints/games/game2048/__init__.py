from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession
from services.games import common
from services.games.registry import GameInfo
from services.games.game2048 import engine

GAME_KEY = "game2048"
MODE = "classic"

GAME = GameInfo(
    category="Puzzle",
    key=GAME_KEY,
    name="2048",
    description="Slide the tiles and merge matching numbers to reach 2048. Play on 4×4, 5×5 or 6×6 boards.",
    icon="🔢",
    endpoint="game2048.lobby",
    accent="#edc22e",
    variants=[(str(n), f"{n}×{n}") for n in engine.SIZES],
    modes=[(MODE, "Classic")],
    ranking="best",
    win_label="Reached 2048",
    summary=lambda s: f"Best tile {s.state.get('best_tile', 0)} · {s.score} pts",
    status_labels={"won": "2048!", "lost": "Game over"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/2048"
)


def _public_state(session, **extra):
    s = session.state
    return {
        "id": session.id,
        "size": s["size"],
        "tiles": s["tiles"],
        "score": s["score"],
        "best_tile": s["best_tile"],
        "reached": s["reached"],
        "moves": session.moves,
        "status": session.status,
        **extra,
    }


def _finish(session):
    session.finish(won=session.state["reached"], score=session.state["score"])


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    saved, best = {}, {}
    if current_user.is_authenticated:
        for s in common.user_sessions(GAME_KEY).filter_by(status=GameSession.IN_PROGRESS):
            saved[s.variant] = s
        rows = (
            common.user_sessions(GAME_KEY)
            .with_entities(GameSession.variant, func.max(GameSession.score))
            .filter(GameSession.status != GameSession.IN_PROGRESS)
            .group_by(GameSession.variant)
        )
        best = dict(rows.all())
    return render_template("games/game2048/lobby.html", game=GAME, sizes=engine.SIZES, saved=saved, best=best)


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    try:
        size = int(request.form.get("size", 4))
    except ValueError:
        abort(400)
    if size not in engine.SIZES:
        abort(400)

    if request.form.get("restart"):
        # End any unfinished game for this size so a fresh one is created below
        for s in common.user_sessions(GAME_KEY).filter_by(variant=str(size), status=GameSession.IN_PROGRESS):
            _finish(s)
        common.commit()

    session, resumed = common.resume_or_create(GAME_KEY, str(size), MODE, lambda: engine.new_state(size))
    if resumed:
        flash("Resumed your saved game.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    best = (
        common.user_sessions(GAME_KEY).filter_by(variant=session.variant)
        .with_entities(func.max(GameSession.score))
        .scalar()
    ) or 0
    return render_template("games/game2048/play.html", game=GAME, session=session, best=best)


@bp.route("/api/<int:session_id>")
@login_required
def api_state(session_id):
    return jsonify(_public_state(common.get_own_session(GAME_KEY, session_id)))


@bp.route("/api/<int:session_id>/move", methods=["POST"])
@login_required
def api_move(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    direction = (common.json_object()).get("direction")
    if direction not in engine.DIRECTIONS:
        return jsonify(error="Invalid direction"), 400

    state = {**session.state, "tiles": [dict(t) for t in session.state["tiles"]]}
    was_reached = state["reached"]
    gained = engine.move(state, direction)
    if gained is None:
        return jsonify(_public_state(session, moved=False))

    # Reassign rather than mutate so SQLAlchemy notices the JSON change
    session.state = state
    session.moves += 1
    if state["over"]:
        _finish(session)
    common.commit()
    return jsonify(_public_state(session, moved=True, gained=gained, just_reached=state["reached"] and not was_reached))
