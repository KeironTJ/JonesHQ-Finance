from datetime import datetime, timezone
from extensions import db


class Transaction(db.Model):
    __tablename__ = 'transactions'

    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey('families.id'), nullable=True, index=True)
    account_id= db.Column(db.Integer, db.ForeignKey('accounts.id'), nullable=True)
    category_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=False)
    vendor_id = db.Column(db.Integer, db.ForeignKey('vendors.id'), nullable=True)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    transaction_date = db.Column(db.Date, nullable=False)
    description = db.Column(db.String(255))
    item = db.Column(db.String(255))  # Specific item/details (e.g., "Weekly shop" when vendor=Tesco)
    assigned_to = db.Column(db.String(100))  # Keiron, Emma, etc.
    payment_type = db.Column(db.String(50))  # BACS, Direct Debit, Card Payment, Transfer
    running_balance = db.Column(db.Numeric(10, 2))  # Balance after transaction
    is_paid = db.Column(db.Boolean, default=False)
    is_fixed = db.Column(db.Boolean, default=False)  # Is this transaction locked from regeneration?
    
    # Optional reference to credit card or loan
    credit_card_id = db.Column(db.Integer, db.ForeignKey('credit_cards.id'), nullable=True)
    loan_id = db.Column(db.Integer, db.ForeignKey('loans.id'), nullable=True)
    
    # Link to paired transfer transaction (for account-to-account transfers)
    linked_transaction_id = db.Column(db.Integer, db.ForeignKey('transactions.id'), nullable=True)
    recurring_payment_id = db.Column(
        db.Integer,
        db.ForeignKey('recurring_payments.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    # Scheduled date this row fulfils, so moving the row doesn't orphan its occurrence.
    recurring_occurrence_date = db.Column(db.Date, nullable=True)
    
    # Computed fields for reporting
    year_month = db.Column(db.String(7))  # 2026-01
    week_year = db.Column(db.String(7))   # 03-2026
    day_name = db.Column(db.String(10))   # Thu, Fri, etc.
    payday_period = db.Column(db.String(7))  # 2026-01 (payday period this transaction falls in)
    
    is_forecasted = db.Column(db.Boolean, default=False)  # True for predicted/forecasted transactions

    # Expense claim group — mirrors Expense.claim_group for reimbursement/partial transactions.
    # Format: 'YYYY-MM' for full-period reimbursements, 'YYYY-MM-P1' etc. for partials.
    # NULL for all non-expense transactions.
    claim_group = db.Column(db.String(20), nullable=True, index=True)

    # Which ExpenseReimbursementGroup this 'Expense Reimbursement' transaction belongs to.
    # Lets multiple groups reimburse in the same period without colliding on claim_group.
    # NULL for all non-reimbursement transactions.
    reimbursement_group_id = db.Column(db.Integer, db.ForeignKey('expense_reimbursement_groups.id'), nullable=True, index=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    
    # Relationships
    vendor = db.relationship('Vendor', back_populates='transactions')
    splits = db.relationship(
        'TransactionSplit', back_populates='transaction', cascade='all, delete-orphan',
        order_by='TransactionSplit.sort_order',
    )

    @property
    def is_split(self):
        return bool(self.splits)

    @property
    def category_lines(self):
        from models.transaction_splits import category_lines
        return category_lines(self)

    def __repr__(self):
        return f'<Transaction {self.transaction_date}: {self.description} - £{self.amount}>'
    
    @staticmethod
    def recalculate_account_balance(account_id):
        """Compatibility wrapper for the finance balance service."""
        from services.finance.balance_service import BalanceService
        BalanceService.recalculate_account_balance(account_id)
