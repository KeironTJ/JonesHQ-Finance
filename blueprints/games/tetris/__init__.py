from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession
from services.games import common
from services.games.registry import GameInfo
from services.games.tetris import engine

GAME_KEY = "tetris"
MODE = "classic"


def _summary(session):
    s = session.state
    if s.get("rejected"):
        return "Result rejected"
    return f"{session.moves} lines · level {s.get('level', s.get('start_level', 1))} · {session.score} pts"


GAME = GameInfo(
    category="Arcade",
    key=GAME_KEY,
    name="Tetris",
    description="Stack falling blocks, clear lines and chase a high score. SRS rotation, hold, ghost piece and a 7-bag.",
    icon="🧱",
    endpoint="tetris.lobby",
    accent="#a259ff",
    variants=[(str(n), f"Level {n}") for n in engine.START_LEVELS],
    modes=[(MODE, "Classic")],
    ranking="best",
    moves_label="lines",
    win_label=f"{engine.WIN_LINES}+ lines",
    summary=_summary,
    default_variant="1",
    status_labels={"won": f"{engine.WIN_LINES}+ lines", "lost": "Game over"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix=f"/games/{GAME_KEY}"
)


def _best_scores():
    rows = (
        common.user_sessions(GAME_KEY)
        .with_entities(GameSession.variant, func.max(GameSession.score))
        .filter(GameSession.status != GameSession.IN_PROGRESS)
        .group_by(GameSession.variant)
    )
    return dict(rows.all())


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    best = _best_scores() if current_user.is_authenticated else {}
    return render_template("games/tetris/lobby.html", game=GAME, levels=engine.START_LEVELS, best=best)


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    try:
        level = int(request.form.get("level", 1))
    except ValueError:
        abort(400)
    if level not in engine.START_LEVELS:
        abort(400)
    # An unfinished session is just an empty container (runs restart from scratch), so reuse it
    session, _ = common.resume_or_create(GAME_KEY, str(level), MODE, lambda: engine.new_state(level))
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    best = _best_scores().get(session.variant, 0) or 0
    return render_template("games/tetris/play.html", game=GAME, session=session, best=best)


@bp.route("/api/<int:session_id>/begin", methods=["POST"])
@login_required
def api_begin(session_id):
    """Start (or restart) a run: issues a fresh seed and resets the server-side clock."""
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400
    session.state = engine.begin_run(session.state)
    common.commit()
    return jsonify(seed=session.state["seed"], start_level=session.state["start_level"])


@bp.route("/api/<int:session_id>/finish", methods=["POST"])
@login_required
def api_finish(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return jsonify(error="This game is over."), 400

    result = engine.parse_result(request.get_json(silent=True))
    reason = "Malformed result" if result is None else engine.validate_result(session.state, result)
    if reason:
        session.state = {**session.state, "rejected": reason}
        session.moves = 0
        session.finish(won=False, score=0)
        common.commit()
        return jsonify(error=f"Result rejected: {reason}."), 400

    previous_best = _best_scores().get(session.variant, 0) or 0
    session.state = {**session.state, **result}
    session.moves = result["lines"]
    session.finish(
        won=result["lines"] >= engine.WIN_LINES,
        score=result["score"],
        duration=round(result["duration_ms"] / 1000),
    )
    common.commit()
    return jsonify(
        score=session.score, lines=session.moves, status=session.status,
        best=max(previous_best, session.score), new_best=session.score > previous_best,
    )
