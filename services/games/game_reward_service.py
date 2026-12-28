from flask import current_app
from flask_login import current_user
from sqlalchemy import select, update

from extensions import db
from models.family import Family
from models.rewards import RewardPointEntry
from services.household.household_access_service import HouseholdAccessService
from services.household.membership_service import HouseholdMembershipService
from services.household.reward_service import RewardService
from services.platform.module_access_service import ModuleAccessService
from utils.db_helpers import family_query, get_family_id


class GameRewardService:
    @staticmethod
    def points_setting():
        return db.session.execute(select(Family.game_reward_points).where(
            Family.id == get_family_id(),
        )).scalar_one()

    @staticmethod
    def update_settings(data):
        HouseholdAccessService.require_owner()
        points = RewardService._integer(data.get('points'), 'points', 10, minimum=0)
        db.session.execute(update(Family).where(Family.id == get_family_id()).values(game_reward_points=points))
        db.session.commit()

    @staticmethod
    def record_daily_win(session):
        if session.mode != 'daily' or session.finished_at is None:
            return
        day = session.finished_at.date()
        if session.puzzle_key != day.isoformat():
            return
        with db.session.no_autoflush:
            # Share the household reward-write lock before reading caps or flushing the game result.
            locked = db.session.execute(update(Family).where(
                Family.id == session.family_id, Family.game_reward_points > 0,
            ).values(id=Family.id))
            if locked.rowcount != 1:
                return
            membership = HouseholdMembershipService.get_membership(current_user, session.family_id)
            if not RewardService.is_participant(membership) or not ModuleAccessService.can_access(
                current_user, 'household', session.family_id,
            ):
                return
            if family_query(RewardPointEntry).filter_by(membership_id=membership.id, game_reward_day=day).first():
                return
            game = current_app.extensions['games_catalog'][session.game]
            db.session.add(RewardPointEntry(
                family_id=session.family_id, membership_id=membership.id,
                game_session_id=session.id, game_reward_day=day, kind='game',
                points=GameRewardService.points_setting(), description=f'Daily {game.name} win',
                created_at=session.finished_at,
            ))
