"""add vendor_id to loans

Revision ID: f3b7d1a9c2e4
Revises: e5a91c3d7b24
Create Date: 2026-12-14 21:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f3b7d1a9c2e4'
down_revision = 'e5a91c3d7b24'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('loans', schema=None) as batch_op:
        batch_op.add_column(sa.Column('vendor_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            'fk_loans_vendor_id_vendors', 'vendors', ['vendor_id'], ['id']
        )


def downgrade():
    with op.batch_alter_table('loans', schema=None) as batch_op:
        batch_op.drop_constraint('fk_loans_vendor_id_vendors', type_='foreignkey')
        batch_op.drop_column('vendor_id')
