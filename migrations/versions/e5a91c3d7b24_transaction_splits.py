"""transaction split lines

Revision ID: e5a91c3d7b24
Revises: c4d8a2f61e07
"""
from alembic import op
import sqlalchemy as sa

revision = 'e5a91c3d7b24'
down_revision = 'c4d8a2f61e07'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'transaction_splits',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('family_id', sa.Integer(), nullable=False),
        sa.Column('transaction_id', sa.Integer(), nullable=True),
        sa.Column('credit_card_transaction_id', sa.Integer(), nullable=True),
        sa.Column('category_id', sa.Integer(), nullable=False),
        sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('assigned_to', sa.String(length=100), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            '(transaction_id IS NULL) <> (credit_card_transaction_id IS NULL)',
            name='ck_transaction_splits_one_parent',
        ),
        sa.ForeignKeyConstraint(['family_id'], ['families.id']),
        sa.ForeignKeyConstraint(['transaction_id'], ['transactions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['credit_card_transaction_id'], ['credit_card_transactions.id'], ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(['category_id'], ['categories.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('transaction_splits', schema=None) as batch_op:
        batch_op.create_index('ix_transaction_splits_family_id', ['family_id'], unique=False)
        batch_op.create_index('ix_transaction_splits_transaction_id', ['transaction_id'], unique=False)
        batch_op.create_index(
            'ix_transaction_splits_credit_card_transaction_id', ['credit_card_transaction_id'], unique=False,
        )
        batch_op.create_index('ix_transaction_splits_category_id', ['category_id'], unique=False)

    with op.batch_alter_table('plan_items', schema=None) as batch_op:
        batch_op.add_column(sa.Column('transaction_split_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_plan_items_transaction_split_id', ['transaction_split_id'], unique=False)
        batch_op.create_foreign_key(
            'fk_plan_items_transaction_split_id',
            'transaction_splits',
            ['transaction_split_id'],
            ['id'],
            ondelete='SET NULL',
        )


def downgrade():
    with op.batch_alter_table('plan_items', schema=None) as batch_op:
        batch_op.drop_constraint('fk_plan_items_transaction_split_id', type_='foreignkey')
        batch_op.drop_index('ix_plan_items_transaction_split_id')
        batch_op.drop_column('transaction_split_id')

    with op.batch_alter_table('transaction_splits', schema=None) as batch_op:
        batch_op.drop_index('ix_transaction_splits_category_id')
        batch_op.drop_index('ix_transaction_splits_credit_card_transaction_id')
        batch_op.drop_index('ix_transaction_splits_transaction_id')
        batch_op.drop_index('ix_transaction_splits_family_id')
    op.drop_table('transaction_splits')
