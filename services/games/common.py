from math import ceil

from flask import abort, jsonify, make_response, request
from flask_login import current_user
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from extensions import db
from models.games import GameSession, utcnow
from services.games.game_reward_service import GameRewardService
from services.games.game_service import GameService
from utils.db_helpers import get_family_id


def today():
    return utcnow().date()


def player_limit_key():
    return str(current_user.id)


def user_sessions(game_key):
    return GameService.own_sessions().filter_by(game=game_key)


def get_own_session(game_key, session_id):
    session = user_sessions(game_key).filter_by(id=session_id).one_or_none()
    if session is None:
        abort(404)
    return session


def new_session(game_key, variant, mode, state, puzzle_key=None):
    return GameSession(
        family_id=get_family_id(), user_id=current_user.id, game=game_key, variant=variant,
        mode=mode, puzzle_key=puzzle_key, state=state,
    )


def get_or_create(game_key, variant, mode, puzzle_key, make_state):
    query = user_sessions(game_key).filter_by(variant=variant, mode=mode, puzzle_key=puzzle_key)
    session = query.one_or_none()
    if session is not None:
        return session
    session = new_session(game_key, variant, mode, make_state(), puzzle_key)
    db.session.add(session)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = query.one_or_none()
        if existing is None:
            raise
        return existing
    return session


def resume_or_create(game_key, variant, mode, make_state):
    session = user_sessions(game_key).filter_by(
        variant=variant, mode=mode, status=GameSession.IN_PROGRESS,
    ).order_by(GameSession.id.desc()).first()
    if session is not None:
        return session, True
    session = new_session(game_key, variant, mode, make_state())
    db.session.add(session)
    commit()
    return session, False


def json_object():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(make_response(jsonify(error='Expected a JSON object.'), 400))
    return data


def update_display_elapsed(session, state, reported):
    if type(reported) is int and reported >= 0:
        wall = int((utcnow() - session.started_at).total_seconds()) + 5
        state['elapsed'] = max(state['elapsed'], min(reported, wall))


def ranked_duration(session, penalty):
    return max(1, ceil((utcnow() - session.started_at).total_seconds())) + penalty


def commit():
    try:
        for session in list(db.session.dirty):
            if isinstance(session, GameSession) and session.status == GameSession.WON:
                if inspect(session).attrs.status.history.has_changes():
                    GameRewardService.record_daily_win(session)
        db.session.commit()
    except StaleDataError:
        db.session.rollback()
        message = 'This game changed in another tab. Reload it and try again.'
        if '/api/' in request.path:
            abort(make_response(jsonify(error=message), 409))
        abort(409, description=message)


def format_duration(seconds):
    if seconds is None:
        return '—'
    hours, remaining = divmod(int(seconds), 3600)
    minutes, seconds = divmod(remaining, 60)
    return f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes}:{seconds:02d}'
