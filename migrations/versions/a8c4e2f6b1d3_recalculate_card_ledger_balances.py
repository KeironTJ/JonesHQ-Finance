"""recalculate card running balances in ledger order

Same-day credits now apply before debits (utils/ledger_order.py), so stored
per-row card balances are rebuilt in that order. Data only.

Revision ID: a8c4e2f6b1d3
Revises: f3b7d1a9c2e4
Create Date: 2026-12-17 09:15:00.000000

"""
from decimal import Decimal

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a8c4e2f6b1d3'
down_revision = 'f3b7d1a9c2e4'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    cards = bind.execute(sa.text('SELECT id, credit_limit FROM credit_cards')).fetchall()
    for card_id, credit_limit in cards:
        limit = Decimal(str(credit_limit or 0))
        rows = bind.execute(sa.text(
            'SELECT id, amount FROM credit_card_transactions WHERE credit_card_id = :card_id '
            'ORDER BY date ASC, CASE WHEN amount < 0 THEN 1 ELSE 0 END ASC, id ASC'
        ), {'card_id': card_id}).fetchall()
        running = Decimal('0')
        updates = []
        for txn_id, amount in rows:
            # Match the ORM's Numeric(10, 2) read: some legacy SQLite rows hold extra precision.
            running += Decimal('%.2f' % float(amount))
            updates.append({
                'id': txn_id,
                'balance': float(running.quantize(Decimal('0.01'))),
                'credit_available': float((limit - abs(running)).quantize(Decimal('0.01'))),
            })
        if updates:
            bind.execute(sa.text(
                'UPDATE credit_card_transactions SET balance = :balance, '
                'credit_available = :credit_available WHERE id = :id'
            ), updates)


def downgrade():
    # Balances are derived data; the previous order is not restored.
    pass
