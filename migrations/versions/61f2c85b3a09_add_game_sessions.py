"""Add household-scoped game sessions.

Revision ID: 61f2c85b3a09
Revises: a8c4e2f6b1d3
"""
from alembic import op
import sqlalchemy as sa


revision = '61f2c85b3a09'
down_revision = 'a8c4e2f6b1d3'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'game_sessions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('family_id', sa.Integer(), sa.ForeignKey('families.id'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('game', sa.String(32), nullable=False),
        sa.Column('variant', sa.String(32), nullable=False),
        sa.Column('mode', sa.String(16), nullable=False),
        sa.Column('puzzle_key', sa.String(32)),
        sa.Column('state', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('moves', sa.Integer(), nullable=False),
        sa.Column('score', sa.Integer(), nullable=False),
        sa.Column('duration', sa.Integer()),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime()),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.UniqueConstraint('family_id', 'user_id', 'game', 'variant', 'mode', 'puzzle_key',
                            name='uq_game_daily_puzzle'),
        sa.CheckConstraint("status IN ('in_progress', 'won', 'lost')", name='ck_game_session_status'),
    )
    op.create_index('ix_game_sessions_family_id', 'game_sessions', ['family_id'])
    op.create_index('ix_game_sessions_user_id', 'game_sessions', ['user_id'])
    op.create_index('ix_game_leaderboard', 'game_sessions', ['game', 'variant', 'mode', 'status'])


def downgrade():
    op.drop_table('game_sessions')
