from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from extensions import limiter
from models.games import GameSession
from services.games import common
from services.games.registry import GameInfo
from services.games.wordle import engine

GAME_KEY = "wordle"
MODES = [("daily", "Daily"), ("random", "Unlimited")]

GAME = GameInfo(
    category="Word",
    key=GAME_KEY,
    name="Wordle",
    description="Guess the hidden word. Pick 2 to 8 letters, play the daily puzzle or go unlimited.",
    icon="🟩",
    endpoint="wordle.lobby",
    accent="#538d4e",
    variants=[(str(n), f"{n} letters") for n in engine.LENGTHS],
    modes=MODES,
    ranking="total",
    moves_label="guesses",
    show_distribution=True,
    summary=lambda s: s.state.get("answer", "").upper(),
    default_variant="5",
)

bp = Blueprint(
    GAME_KEY,
    __name__,
    url_prefix="/games/wordle"
)


def _today():
    return common.today()


def _user_sessions():
    return common.user_sessions(GAME_KEY)


def _get_own_session(session_id):
    return common.get_own_session(GAME_KEY, session_id)


def _public_state(session):
    answer = session.state["answer"]
    guesses = session.state.get("guesses", [])
    data = {
        "id": session.id,
        "length": len(answer),
        "mode": session.mode,
        "puzzle_key": session.puzzle_key,
        "max_guesses": session.state.get("max_guesses", engine.MAX_GUESSES),
        "guesses": [{"word": g, "result": engine.score_guess(answer, g)} for g in guesses],
        "status": session.status,
        "score": session.score,
    }
    if session.finished:
        data["answer"] = answer
    return data


@bp.route("/", strict_slashes=False)
@login_required
def lobby():
    daily_status, saved = {}, []
    if current_user.is_authenticated:
        today = _today().isoformat()
        for s in _user_sessions().filter_by(mode="daily", puzzle_key=today):
            daily_status[s.variant] = s
        saved = (
            _user_sessions()
            .filter_by(mode="random", status=GameSession.IN_PROGRESS)
            .order_by(GameSession.updated_at.desc())
            .all()
        )
    return render_template(
        "games/wordle/lobby.html",
        game=GAME,
        lengths=list(engine.LENGTHS),
        daily_status=daily_status,
        saved={s.variant: s for s in saved},
        max_guesses=engine.MAX_GUESSES,
    )


@bp.route("/start", methods=["POST"])
@login_required
@limiter.limit("30 per minute", key_func=common.player_limit_key, override_defaults=False)
def start():
    try:
        length = int(request.form.get("length", 5))
    except ValueError:
        length = 5
    mode = request.form.get("mode", "random")
    if length not in engine.LENGTHS or mode not in dict(MODES):
        abort(400)
    variant = str(length)

    if mode == "daily":
        today = _today()
        session = common.get_or_create(
            GAME_KEY, variant, "daily", today.isoformat(),
            lambda: {"answer": engine.daily_answer(length, today), "guesses": [], "max_guesses": engine.MAX_GUESSES},
        )
        return redirect(url_for(".play", session_id=session.id))

    session, resumed = common.resume_or_create(
        GAME_KEY, variant, "random",
        lambda: {"answer": engine.random_answer(length), "guesses": [], "max_guesses": engine.MAX_GUESSES},
    )
    if resumed:
        flash("Resumed your saved game.", "info")
    return redirect(url_for(".play", session_id=session.id))


@bp.route("/play/<int:session_id>")
@login_required
def play(session_id):
    session = _get_own_session(session_id)
    return render_template("games/wordle/play.html", game=GAME, session=session, length=int(session.variant))


@bp.route("/api/<int:session_id>")
@login_required
def api_state(session_id):
    return jsonify(_public_state(_get_own_session(session_id)))


@bp.route("/api/<int:session_id>/guess", methods=["POST"])
@login_required
def api_guess(session_id):
    session = _get_own_session(session_id)
    if session.finished:
        return jsonify(error="This game is already over."), 400

    guess = str((common.json_object()).get("guess", "")).strip().lower()
    answer = session.state["answer"]
    if len(guess) != len(answer):
        return jsonify(error="Not enough letters" if len(guess) < len(answer) else "Too many letters"), 400
    if not engine.is_valid_guess(guess, len(answer)):
        return jsonify(error="Not in word list"), 400

    guesses = session.state.get("guesses", []) + [guess]
    max_guesses = session.state.get("max_guesses", engine.MAX_GUESSES)
    # Reassign rather than mutate so SQLAlchemy notices the JSON change
    session.state = {**session.state, "guesses": guesses}
    session.moves = len(guesses)

    if guess == answer:
        session.finish(won=True, score=engine.points_for(len(answer), len(guesses)))
    elif len(guesses) >= max_guesses:
        session.finish(won=False)
    common.commit()
    return jsonify(_public_state(session))


@bp.route("/api/<int:session_id>/forfeit", methods=["POST"])
@login_required
def api_forfeit(session_id):
    session = _get_own_session(session_id)
    if session.mode == "daily":
        return jsonify(error="You can't give up on the daily puzzle."), 400
    if not session.finished:
        session.finish(won=False)
        common.commit()
    return jsonify(_public_state(session))
