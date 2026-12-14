from collections import namedtuple
from datetime import datetime, timezone

from extensions import db


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


CategoryLine = namedtuple(
    'CategoryLine', 'category_id category amount assigned_to description split',
)


def category_lines(parent):
    """Return the lines a bank/card transaction contributes to category reports.

    A split transaction contributes one line per split; an unsplit one
    contributes itself as a single line.
    """
    if parent.splits:
        return [
            CategoryLine(
                split.category_id, split.category, split.amount,
                split.assigned_to or parent.assigned_to, split.description, split,
            )
            for split in parent.splits
        ]
    return [CategoryLine(
        parent.category_id, parent.category, parent.amount, parent.assigned_to, None, None,
    )]


class TransactionSplit(db.Model):
    """One categorised line of a bank or card transaction.

    The parent row's ``amount`` stays the real money movement; split lines only
    divide it between categories, people and plan items. Line amounts carry the
    parent's sign and must sum exactly to the parent amount.
    """
    __tablename__ = 'transaction_splits'
    __table_args__ = (
        db.CheckConstraint(
            '(transaction_id IS NULL) <> (credit_card_transaction_id IS NULL)',
            name='ck_transaction_splits_one_parent',
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey('families.id'), nullable=False, index=True)
    transaction_id = db.Column(
        db.Integer, db.ForeignKey('transactions.id', ondelete='CASCADE'), nullable=True, index=True,
    )
    credit_card_transaction_id = db.Column(
        db.Integer, db.ForeignKey('credit_card_transactions.id', ondelete='CASCADE'),
        nullable=True, index=True,
    )
    category_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=False, index=True)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    description = db.Column(db.String(255), nullable=True)
    assigned_to = db.Column(db.String(100), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=_utc_now)
    updated_at = db.Column(db.DateTime, default=_utc_now, onupdate=_utc_now)

    category = db.relationship('Category')
    transaction = db.relationship('Transaction', back_populates='splits')
    credit_card_transaction = db.relationship('CreditCardTransaction', back_populates='splits')
    # No delete cascade: deleting a line unlinks its plan items rather than deleting them.
    plan_items = db.relationship('PlanItem', back_populates='transaction_split')

    @property
    def parent(self):
        return self.transaction or self.credit_card_transaction

    @property
    def effective_assigned_to(self):
        if self.assigned_to:
            return self.assigned_to
        return self.parent.assigned_to if self.parent is not None else None

    def __repr__(self):
        return f'<TransactionSplit {self.id}: {self.category_id} £{self.amount}>'
