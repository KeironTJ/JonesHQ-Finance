from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from extensions import db, limiter
from models.games import GameSession, utcnow
from services.games import common
from services.games.registry import GameInfo
from services.games.connect4 import engine

GAME_KEY = "connect4"
MODE = "classic"
LEVELS = [("easy", "Easy"), ("medium", "Medium"), ("hard", "Hard")]
LEVEL_LABELS = dict(LEVELS)
WIN_POINTS = {"easy": 10, "medium": 25, "hard": 60}
FIRST_CHOICES = ("player", "computer")


def points_for(level, result, player_moves):
    """Win = level points plus up to 20% for quick wins; draw = a third; loss = 0."""
    base = WIN_POINTS[level]
    if result == "win":
        return base + round(base * max(0, 21 - player_moves) / 85)
    if result == "draw":
        return base // 3
    return 0


def _summary(s):
    # The status badge already says Won/Lost; call out draws and resignations explicitly
    prefix = "Draw · " if s.state.get("result") == "draw" else "Resigned · " if s.state.get("abandoned") else ""
    return f"{prefix}{s.moves} move{'s' if s.moves != 1 else ''} · {s.score} pts"


GAME = GameInfo(
    category="Strategy",
    key=GAME_KEY,
    name="Connect Four",
    description="Drop discs and line up four before the computer does. Three AI levels, from friendly to ruthless.",
    icon="🔴",
    endpoint="connect4.lobby",
    accent="#e63946",
    variants=LEVELS,
    modes=[(MODE, "Classic")],
    ranking="total",
    moves_label="moves",
    win_label="Wins",
    default_variant="medium",
    summary=_summary,
    status_labels={"won": "Won", "lost": "Lost"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/connect4"
)


def _new_state(level, first):
    board = engine.new_board()
    history = []
    if first == "computer":
        col = engine.choose_move(board, engine.COMPUTER, level)
        board, row = engine.drop(board, col, engine.COMPUTER)
        history.append({"col": col, "row": row, "piece": engine.COMPUTER})
    return {
        "level": level, "first": first, "board": board, "history": history,
        "result": None, "winner_cells": None, "abandoned": False,
    }


def records():
    """{level: {"win", "draw", "loss", "played", "points"}} for a user's finished games."""
    out = {v: {"win": 0, "draw": 0, "loss": 0, "played": 0, "points": 0} for v, _ in LEVELS}
    finished = common.user_sessions(GAME_KEY).filter(
        GameSession.status != GameSession.IN_PROGRESS,
    )
    for s in finished:
        rec = out.get(s.variant)
        if rec is None:
            continue
        rec[s.state.get("result") or "loss"] += 1
        rec["played"] += 1
        rec["points"] += s.score
    return out


def _public_state(session, **extra):
    s = session.state
    return {
        "id": session.id,
        "level": session.variant,
        "first": s["first"],
        "grid": engine.to_grid(s["board"]),
        "history": s["history"],
        "status": session.status,
        "result": s["result"],
        "winner_cells": s["winner_cells"],
        "moves": session.moves,
        "score": session.score,
        "duration": session.duration,
        "record": records()[session.variant],
        **extra,
    }


def _finish(session, state, result):
    state["result"] = result
    session.state = state
    duration = int((utcnow() - session.started_at).total_seconds())
    session.finish(won=result == "win", score=points_for(session.variant, result, session.moves), duration=duration)


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    saved, recs = {}, {}
    if current_user.is_authenticated:
        recs = records()
        for s in common.user_sessions(GAME_KEY).filter_by(status=GameSession.IN_PROGRESS):
            saved[s.variant] = s
    return render_template(
        "games/connect4/lobby.html", game=GAME, levels=LEVELS, saved=saved, records=recs, win_points=WIN_POINTS,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    level = request.form.get("level", GAME.default_variant)
    first = request.form.get("first", "player")
    if level not in LEVEL_LABELS or first not in FIRST_CHOICES:
        abort(400)

    if request.form.get("restart"):
        # Abandoning an unfinished game counts as a loss (untouched games are simply discarded)
        for s in common.user_sessions(GAME_KEY).filter_by(variant=level, status=GameSession.IN_PROGRESS):
            if s.moves == 0:
                db.session.delete(s)
            else:
                _finish(s, {**s.state, "abandoned": True}, "loss")
        common.commit()

    session, resumed = common.resume_or_create(GAME_KEY, level, MODE, lambda: _new_state(level, first))
    if resumed:
        flash("Resumed your unfinished game.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    return render_template(
        "games/connect4/play.html", game=GAME, session=session, level_label=LEVEL_LABELS.get(session.variant, session.variant),
        win_points=WIN_POINTS[session.variant],
    )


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
    column = (common.json_object()).get("column")
    state = {**session.state, "history": list(session.state["history"])}
    try:
        board, row = engine.drop(state["board"], column, engine.PLAYER)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

    player_move = {"col": column, "row": row, "piece": engine.PLAYER}
    state["history"].append(player_move)
    state["board"] = board
    session.moves += 1
    ai_move = None

    cells = engine.winning_cells(board, engine.PLAYER)
    if cells:
        state["winner_cells"] = cells
        _finish(session, state, "win")
    elif engine.is_full(board):
        _finish(session, state, "draw")
    else:
        col = engine.choose_move(board, engine.COMPUTER, session.variant)
        board, row = engine.drop(board, col, engine.COMPUTER)
        ai_move = {"col": col, "row": row, "piece": engine.COMPUTER}
        state["history"].append(ai_move)
        state["board"] = board
        cells = engine.winning_cells(board, engine.COMPUTER)
        if cells:
            state["winner_cells"] = cells
            _finish(session, state, "loss")
        elif engine.is_full(board):
            _finish(session, state, "draw")
        else:
            # Reassign rather than mutate so SQLAlchemy notices the JSON change
            session.state = state
    common.commit()
    return jsonify(_public_state(session, player_move=player_move, ai_move=ai_move))
