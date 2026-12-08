"""recurring payment assignee and payment type

Revision ID: a7c3e91d5b20
Revises: 91be0a73d426
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7c3e91d5b20'
down_revision = '91be0a73d426'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('recurring_payments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('assigned_to', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('payment_type', sa.String(length=50), nullable=True))


def downgrade():
    with op.batch_alter_table('recurring_payments', schema=None) as batch_op:
        batch_op.drop_column('payment_type')
        batch_op.drop_column('assigned_to')
