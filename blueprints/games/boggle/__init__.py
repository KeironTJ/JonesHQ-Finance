from datetime import datetime

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from extensions import limiter
from models.games import GameSession, utcnow
from services.games import common
from services.games.registry import GameInfo
from services.games.boggle import engine

GAME_KEY = "boggle"
MODES = [("daily", "Daily"), ("random", "Unlimited")]
SIZES = [("4", "4×4"), ("5", "5×5")]


def _summary(s):
    found = len(s.state.get("found", []))
    return f"{s.score} pts · {found}/{s.state.get('total_words', '?')} words"


# Win/loss: every board gets a points target (see engine.target_for). Reaching it when the
# clock runs out (or the player ends early) is a win, otherwise a loss. Leaderboards rank by
# best single-game score either way, so a missed target still counts for "Best score".
GAME = GameInfo(
    category="Word",
    key=GAME_KEY,
    name="Boggle",
    description="Find as many words as you can in a grid of letter dice before the 3-minute timer runs out.",
    icon="🔠",
    endpoint="boggle.lobby",
    accent="#e8a33d",
    variants=SIZES,
    modes=MODES,
    ranking="best",
    moves_label="words",
    win_label="Targets hit",
    default_variant="4",
    summary=_summary,
    status_labels={"won": "Target hit", "lost": "Missed target"},
)

bp = Blueprint(
    GAME_KEY, __name__, url_prefix="/games/boggle"
)


def _new_state(size, board):
    words = engine.solve(board, engine.MIN_LENGTH[size])
    total_points = sum(engine.points_for(w) for w in words)
    return {
        "size": size, "board": board, "min_len": engine.MIN_LENGTH[size], "started": None, "found": [],
        "total_words": len(words), "total_points": total_points,
        "target": engine.target_for(size, total_points),
    }


def _elapsed(state):
    if not state.get("started"):
        return 0.0
    return max(0.0, (utcnow() - datetime.fromisoformat(state["started"])).total_seconds())


def _seconds_left(state):
    return max(0.0, engine.GAME_SECONDS - _elapsed(state))


def _start_clock(session):
    """The 3 minutes start the first time the player sees the board."""
    if session.finished or session.state.get("started"):
        return
    now = utcnow()
    session.state = {**session.state, "started": now.isoformat()}
    session.started_at = now
    common.commit()


def _score(state):
    return sum(engine.points_for(w) for w in state["found"])


def _finish(session):
    if session.finished:
        return
    state = session.state
    score = _score(state)
    duration = int(min(_elapsed(state), engine.GAME_SECONDS))
    session.moves = len(state["found"])
    session.finish(won=score >= state["target"], score=score, duration=duration)


def _expire_if_needed(session, grace=0):
    """Finish a game whose clock has run out. Returns True if it is (now) finished."""
    if not session.finished and session.state.get("started") and _elapsed(session.state) > engine.GAME_SECONDS + grace:
        _finish(session)
        common.commit()
    return session.finished


def _public_state(session, **extra):
    s = session.state
    data = {
        "id": session.id,
        "size": s["size"],
        "board": s["board"],
        "min_len": s["min_len"],
        "mode": session.mode,
        "status": session.status,
        "found": s["found"],
        "score": _score(s),
        "target": s["target"],
        "total_words": s["total_words"],
        "total_seconds": engine.GAME_SECONDS,
        "seconds_left": 0 if session.finished else round(_seconds_left(s), 2),
        **extra,
    }
    if session.finished:
        data["all_words"] = list(engine.solve(s["board"], s["min_len"]))
        data["total_points"] = s["total_points"]
        data["duration"] = session.duration
    return data


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    daily_status, saved, best = {}, {}, {}
    if current_user.is_authenticated:
        for s in common.user_sessions(GAME_KEY).filter_by(status=GameSession.IN_PROGRESS):
            _expire_if_needed(s)
        today = common.today().isoformat()
        for s in common.user_sessions(GAME_KEY).filter_by(mode="daily", puzzle_key=today):
            daily_status[s.variant] = s
        for s in common.user_sessions(GAME_KEY).filter_by(mode="random", status=GameSession.IN_PROGRESS):
            saved[s.variant] = s
        rows = (
            common.user_sessions(GAME_KEY).with_entities(GameSession.mode, GameSession.variant, func.max(GameSession.score))
            .filter(GameSession.status != GameSession.IN_PROGRESS)
            .group_by(GameSession.mode, GameSession.variant)
        )
        best = {(m, v): score for m, v, score in rows.all()}
    return render_template(
        "games/boggle/lobby.html", game=GAME, sizes=SIZES, daily_status=daily_status, saved=saved, best=best,
        seconds_left=lambda s: _seconds_left(s.state), game_seconds=engine.GAME_SECONDS,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    variant = request.form.get("size")
    mode = request.form.get("mode", "random")
    if variant not in dict(SIZES) or mode not in dict(MODES):
        abort(400)
    size = int(variant)

    if mode == "daily":
        today = common.today()
        session = common.get_or_create(
            GAME_KEY, variant, "daily", today.isoformat(),
            lambda: _new_state(size, engine.daily_board(size, today)),
        )
    else:
        for s in common.user_sessions(GAME_KEY).filter_by(mode="random", variant=variant, status=GameSession.IN_PROGRESS):
            _expire_if_needed(s)
        session, resumed = common.resume_or_create(
            GAME_KEY, variant, "random", lambda: _new_state(size, engine.random_board(size)),
        )
        if resumed and session.state.get("started"):
            flash("Resumed your current board.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if not _expire_if_needed(session):
        _start_clock(session)
    return render_template("games/boggle/play.html", game=GAME, session=session)


@bp.route("/api/<int:session_id>")
@login_required
def api_state(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if not _expire_if_needed(session):
        _start_clock(session)
    return jsonify(_public_state(session))


def _reject(session, code, reason, **extra):
    return jsonify(ok=False, code=code, reason=reason, points=0, found=session.state["found"],
                   score=_score(session.state), status=session.status, **extra)


@bp.route("/api/<int:session_id>/word", methods=["POST"])
@login_required
def api_word(session_id):
    session = common.get_own_session(GAME_KEY, session_id)
    if session.finished:
        return _reject(session, "over", "This game is over.")
    _start_clock(session)
    if _expire_if_needed(session, grace=engine.GRACE_SECONDS):
        return _reject(session, "time", "Time's up!", game=_public_state(session))

    state = session.state
    raw = (common.json_object()).get("word")
    word = raw.strip().lower() if isinstance(raw, str) else ""
    if not word.isascii() or not word.isalpha():
        return _reject(session, "invalid", "Letters only.")
    if len(word) < state["min_len"]:
        return _reject(session, "short", f"Too short – at least {state['min_len']} letters.")
    if len(word) > engine.MAX_WORD_LEN:
        return _reject(session, "long", f"Words over {engine.MAX_WORD_LEN} letters aren't in the word list.")
    if word in state["found"]:
        return _reject(session, "dup", "Already found!", word=word)
    path = engine.find_path(state["board"], word)
    if path is None:
        return _reject(session, "board", "Not on the board.", word=word)
    if word not in engine.dictionary(state["min_len"]):
        return _reject(session, "dict", "Not in the word list.", word=word, path=path)

    found = state["found"] + [word]
    session.state = {**state, "found": found}
    session.moves = len(found)
    session.score = _score(session.state)
    common.commit()
    return jsonify(ok=True, code="ok", reason="", word=word, path=path, points=engine.points_for(word),
                   found=found, score=session.score, status=session.status)


@bp.route("/api/<int:session_id>/finish", methods=["POST"])
@login_required
def api_finish(session_id):
    """End the game: called when the client's timer hits zero or the player stops early."""
    session = common.get_own_session(GAME_KEY, session_id)
    if not session.finished:
        _finish(session)
        common.commit()
    return jsonify(_public_state(session))
