import time

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import db, limiter
from models.games import GameSession
from services.games import common
from services.games.game_service import GameService
from services.games.registry import GameInfo
from services.games.snake import engine

GAME_KEY = "snake"
MODE = "classic"
SPEED_LABELS = {"slow": "Slow", "normal": "Normal", "fast": "Fast"}

GAME = GameInfo(
    key=GAME_KEY,
    name="Snake",
    description="Eat apples, grow longer and don't bite your own tail. Three speeds – faster means more points per apple.",
    icon="🐍",
    endpoint="snake.lobby",
    accent="#4caf50",
    category="Arcade",
    variants=list(SPEED_LABELS.items()),
    modes=[(MODE, "Classic")],
    ranking="best",
    moves_label="apples",
    win_label="Perfect games",
    default_variant="normal",
    summary=lambda s: f"{s.moves} apple{'' if s.moves == 1 else 's'} · {s.score} pts",
    status_labels={"won": "Perfect!", "lost": "Game over"},
)

bp = Blueprint(GAME_KEY, __name__, url_prefix="/games/snake")


def _best(variant):
    return (
        common.user_sessions(GAME_KEY).filter_by(variant=variant)
        .with_entities(func.max(GameSession.score))
        .filter(GameSession.status != GameSession.IN_PROGRESS)
        .scalar()
    ) or 0


def _abandon_runs():
    for s in common.user_sessions(GAME_KEY).filter_by(status=GameSession.IN_PROGRESS):
        s.state = {**s.state, "abandoned": True}
        s.finish(won=False, score=0)


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    best = {}
    if current_user.is_authenticated:
        rows = (
            common.user_sessions(GAME_KEY)
            .with_entities(GameSession.variant, func.max(GameSession.score))
            .filter(GameSession.status != GameSession.IN_PROGRESS)
            .group_by(GameSession.variant)
        )
        best = dict(rows.all())
    top = {v: GameService.leaderboard(GAME, v, MODE, "all", "household", limit=5) for v in SPEED_LABELS}
    return render_template(
        "games/snake/lobby.html", game=GAME, speeds=SPEED_LABELS, ticks=engine.SPEEDS, best=best, top=top,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    speed = request.form.get("speed", "normal")
    if speed not in engine.SPEEDS:
        abort(400)
    # Real-time runs can't be resumed, so any unfinished run is abandoned
    _abandon_runs()
    session = common.new_session(GAME_KEY, speed, MODE, {})
    db.session.add(session)
    common.commit()
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if not session.finished:
        # Every page load gets a fresh seed, so reloading can't be used to rehearse a food layout
        session.state = {"seed": engine.new_seed(), "issued": time.time()}
        common.commit()
    tick_ms, multiplier = engine.SPEEDS[session.variant]
    return render_template(
        "games/snake/play.html", game=GAME, session=session, best=_best(session.variant),
        speed_label=SPEED_LABELS[session.variant], tick_ms=tick_ms, multiplier=multiplier,
    )


def _reject(session, reason):
    session.state = {**session.state, "rejected": reason}
    session.finish(won=False, score=0)
    common.commit()
    return jsonify(error="Your run could not be verified, so it wasn't scored."), 400


@bp.route("/api/<int:session_id>/finish", methods=["POST"])
@login_required
def api_finish(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    if "seed" not in session.state:
        return jsonify(error="This game hasn't started."), 400

    data = common.json_object()
    ticks = data.get("ticks")
    inputs = engine.validate_inputs(data.get("inputs"), ticks)
    if inputs is None:
        return _reject(session, "malformed")

    tick_ms, _ = engine.SPEEDS[session.variant]
    elapsed = time.time() - session.state.get("issued", 0)
    if elapsed < ticks * tick_ms / 1000 * current_app.config.get("SNAKE_MIN_TIME_RATIO", 0.75):
        return _reject(session, "too fast")

    game = engine.replay(session.state["seed"], inputs, ticks)
    if game.alive or game.tick != ticks:
        return _reject(session, "replay mismatch")

    previous_best = _best(session.variant)
    score = engine.score_for(game.apples, session.variant)
    session.state = {**session.state, "apples": game.apples, "ticks": ticks, "length": len(game.snake)}
    session.moves = game.apples
    session.finish(won=game.full, score=score, duration=round(ticks * tick_ms / 1000))
    common.commit()
    return jsonify(
        status=session.status, score=score, apples=game.apples, ticks=ticks, duration=session.duration,
        best=max(previous_best, score), new_best=score > previous_best,
    )
