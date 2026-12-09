"""recurring occurrence date on generated transactions

Revision ID: c4d8a2f61e07
Revises: a7c3e91d5b20
"""
from alembic import op
import sqlalchemy as sa

revision = 'c4d8a2f61e07'
down_revision = 'a7c3e91d5b20'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('recurring_occurrence_date', sa.Date(), nullable=True))
    with op.batch_alter_table('credit_card_transactions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('recurring_occurrence_date', sa.Date(), nullable=True))


def downgrade():
    with op.batch_alter_table('credit_card_transactions', schema=None) as batch_op:
        batch_op.drop_column('recurring_occurrence_date')
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_column('recurring_occurrence_date')
