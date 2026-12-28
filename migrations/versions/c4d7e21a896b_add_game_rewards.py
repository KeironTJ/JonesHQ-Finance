"""Award household points for daily game wins.

Revision ID: c4d7e21a896b
Revises: 61f2c85b3a09
"""
from alembic import op
import sqlalchemy as sa


revision = 'c4d7e21a896b'
down_revision = '61f2c85b3a09'
branch_labels = None
depends_on = None

FAMILY_CHECK = 'ck_family_game_reward_points'
KIND_CHECK = 'ck_reward_points_kind'
GAME_CHECK = 'ck_reward_points_game_source'
SESSION_FK = 'fk_reward_points_game_session'
SESSION_UNIQUE = 'uq_reward_points_game_session'
DAY_UNIQUE = 'uq_reward_points_game_day'


def _kind_check(games):
    positive = "'earned','returned','bonus','milestone'" + (",'game'" if games else '')
    return f"(kind IN ({positive}) AND points > 0) OR (kind IN ('reserved','deduction') AND points < 0)"


def upgrade():
    op.execute(sa.text(
        'ALTER TABLE families ADD COLUMN game_reward_points INTEGER NOT NULL DEFAULT 0 '
        f'CONSTRAINT {FAMILY_CHECK} CHECK (game_reward_points BETWEEN 0 AND 10)'
    ))
    with op.batch_alter_table('reward_points') as batch:
        batch.add_column(sa.Column('game_session_id', sa.Integer()))
        batch.add_column(sa.Column('game_reward_day', sa.Date()))
        batch.create_foreign_key(SESSION_FK, 'game_sessions', ['game_session_id'], ['id'], ondelete='SET NULL')
        batch.create_unique_constraint(SESSION_UNIQUE, ['game_session_id'])
        batch.create_unique_constraint(DAY_UNIQUE, ['membership_id', 'game_reward_day'])
        batch.drop_constraint(KIND_CHECK, type_='check')
        batch.create_check_constraint(KIND_CHECK, _kind_check(True))
        batch.create_check_constraint(
            GAME_CHECK, "(kind = 'game' AND game_reward_day IS NOT NULL) OR "
            "(kind <> 'game' AND game_reward_day IS NULL AND game_session_id IS NULL)",
        )


def downgrade():
    # Keep balances intact if any awarded points have already been spent.
    op.execute(sa.text(
        "UPDATE reward_points SET kind = 'bonus', game_session_id = NULL, game_reward_day = NULL WHERE kind = 'game'"
    ))
    with op.batch_alter_table('reward_points') as batch:
        batch.drop_constraint(GAME_CHECK, type_='check')
        batch.drop_constraint(KIND_CHECK, type_='check')
        batch.create_check_constraint(KIND_CHECK, _kind_check(False))
        batch.drop_constraint(DAY_UNIQUE, type_='unique')
        batch.drop_constraint(SESSION_UNIQUE, type_='unique')
        batch.drop_constraint(SESSION_FK, type_='foreignkey')
        batch.drop_column('game_reward_day')
        batch.drop_column('game_session_id')
    if op.get_bind().dialect.name == 'sqlite':
        # Native DROP COLUMN removes the inline check without rebuilding the referenced families table.
        op.execute(sa.text('ALTER TABLE families DROP COLUMN game_reward_points'))
    else:
        op.drop_column('families', 'game_reward_points')
