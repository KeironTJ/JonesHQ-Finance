from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from extensions import db


def test_games_migration_round_trip_preserves_existing_reward_ledger():
    sessions = import_module('migrations.versions.61f2c85b3a09_add_game_sessions')
    rewards = import_module('migrations.versions.c4d7e21a896b_add_game_rewards')
    engine = create_engine('sqlite://')
    with engine.begin() as connection:
        db.metadata.create_all(connection)
        with Operations.context(MigrationContext.configure(connection)):
            rewards.downgrade()
            sessions.downgrade()
            assert 'game_sessions' not in inspect(connection).get_table_names()
            connection.execute(text(
                "INSERT INTO families (id, name, created_at) VALUES (1, 'Fixture', CURRENT_TIMESTAMP)"
            ))
            connection.execute(text(
                "INSERT INTO reward_points (family_id, kind, points, description, created_at) "
                "VALUES (1, 'bonus', 5, 'Existing bonus', CURRENT_TIMESTAMP)"
            ))
            sessions.upgrade()
            rewards.upgrade()
            assert connection.execute(text('SELECT game_reward_points FROM families')).scalar_one() == 0
            assert connection.execute(text('SELECT points FROM reward_points')).scalar_one() == 5
            assert {key['name'] for key in inspect(connection).get_unique_constraints('reward_points')} >= {
                'uq_reward_points_game_session', 'uq_reward_points_game_day', 'uq_reward_points_job',
            }
            connection.execute(text(
                "INSERT INTO reward_points (family_id, kind, points, description, created_at, game_reward_day) "
                "VALUES (1, 'game', 2, 'Daily win', CURRENT_TIMESTAMP, '2026-01-01')"
            ))
            rewards.downgrade()
            sessions.downgrade()
            assert connection.execute(text('SELECT kind, points FROM reward_points ORDER BY id')).all() == [
                ('bonus', 5), ('bonus', 2),
            ]
    engine.dispose()
