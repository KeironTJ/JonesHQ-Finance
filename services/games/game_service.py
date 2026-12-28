import hashlib
import hmac
from datetime import timedelta

from flask import current_app
from flask_login import current_user
from sqlalchemy import and_, case, func

from extensions import db
from models.family import HouseholdMembership
from models.games import GameSession, utcnow
from models.users import User
from utils.db_helpers import family_query, get_family_id


class GameService:
    @staticmethod
    def own_sessions():
        return family_query(GameSession).filter_by(user_id=current_user.id)

    @staticmethod
    def in_progress():
        return GameService.own_sessions().filter_by(status=GameSession.IN_PROGRESS).order_by(
            GameSession.updated_at.desc(), GameSession.id.desc(),
        ).limit(10).all()

    @staticmethod
    def stats():
        return GameService.own_sessions().filter(GameSession.status != GameSession.IN_PROGRESS).with_entities(
            GameSession.game, GameSession.variant, GameSession.mode,
            func.count().label('played'),
            func.sum(case((GameSession.status == GameSession.WON, 1), else_=0)).label('wins'),
            func.sum(GameSession.score).label('points'),
            func.max(GameSession.score).label('best_score'),
            func.min(case((GameSession.status == GameSession.WON, GameSession.duration))).label('best_time'),
        ).group_by(GameSession.game, GameSession.variant, GameSession.mode).order_by(
            GameSession.game, GameSession.variant, GameSession.mode,
        ).all()

    @staticmethod
    def recent_games():
        return GameService.own_sessions().filter(GameSession.status != GameSession.IN_PROGRESS).order_by(
            GameSession.finished_at.desc(), GameSession.id.desc(),
        ).limit(15).all()

    @staticmethod
    def leaderboard(game, variant, mode, period, scope, limit=50):
        household = scope == 'household'
        won = GameSession.status == GameSession.WON
        wins = func.sum(case((won, 1), else_=0))
        played = func.count(GameSession.id)
        points = func.sum(GameSession.score)
        best_score = func.max(GameSession.score)
        best_time = func.min(case((won, GameSession.duration)))
        avg_moves = func.avg(case((won, GameSession.moves)))
        # The global exception projects only game aggregates and anonymous player keys, never state or identity.
        query = family_query(GameSession) if household else db.session.query(GameSession)
        player = func.coalesce(func.nullif(HouseholdMembership.member_name, ''), User.name)
        query = query.join(HouseholdMembership, and_(
            HouseholdMembership.user_id == GameSession.user_id,
            HouseholdMembership.family_id == GameSession.family_id,
        )).join(User, User.id == GameSession.user_id).filter(
            User.is_active.is_(True), GameSession.game == game.key, GameSession.variant == variant,
            GameSession.mode == mode, GameSession.status != GameSession.IN_PROGRESS,
        )
        if period == 'today':
            query = query.filter(GameSession.finished_at >= utcnow().replace(hour=0, minute=0, second=0, microsecond=0))
        elif period == 'week':
            query = query.filter(GameSession.finished_at >= utcnow() - timedelta(days=7))
        group = [GameSession.family_id, GameSession.user_id]
        if household:
            group.append(player)
        order = {
            'best': (best_score.desc(), played),
            'fastest': (best_time.is_(None), best_time, wins.desc()),
            'total': (points.desc(), wins.desc(), played),
        }[game.ranking]
        rows = query.with_entities(
            *group, played.label('played'), wins.label('wins'), points.label('points'),
            best_score.label('best_score'), best_time.label('best_time'), avg_moves.label('avg_moves'),
        ).group_by(*group).order_by(*order, GameSession.family_id, GameSession.user_id).limit(limit)
        return [{
            'player': row[2] if household else GameService._alias(row.family_id, row.user_id),
            'played': row.played, 'wins': row.wins, 'points': row.points,
            'best_score': row.best_score, 'best_time': row.best_time, 'avg_moves': row.avg_moves,
        } for row in rows]

    @staticmethod
    def _alias(family_id, user_id):
        if user_id == current_user.id and family_id == get_family_id():
            return 'You'
        secret = current_app.secret_key
        key = secret.encode() if isinstance(secret, str) else secret
        digest = hmac.new(key, f'games:{family_id}:{user_id}'.encode(), hashlib.sha256).hexdigest()
        return f'Player {digest[:12]}'
