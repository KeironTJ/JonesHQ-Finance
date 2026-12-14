from extensions import db
from datetime import datetime, timezone


class Loan(db.Model):
    __tablename__ = 'loans'

    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey('families.id'), nullable=True, index=True)
    name = db.Column(db.String(100), nullable=False)# EE, JN Bank, Loft Loan, etc.
    loan_value = db.Column(db.Numeric(10, 2), nullable=False)  # Original loan amount
    principal = db.Column(db.Numeric(10, 2), nullable=False)   # Original principal (same as loan_value)
    current_balance = db.Column(db.Numeric(10, 2), nullable=False)
    annual_apr = db.Column(db.Numeric(5, 2), nullable=False)
    monthly_apr = db.Column(db.Numeric(11, 8), nullable=False)
    monthly_payment = db.Column(db.Numeric(10, 2), nullable=False)
    calculated_payment = db.Column(db.Numeric(10, 2))  # Calculated vs actual
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    term_months = db.Column(db.Integer, nullable=False)
    
    # Default Payment Account
    default_payment_account_id = db.Column(db.Integer, db.ForeignKey('accounts.id'), nullable=True)

    # Lender used as the vendor on generated payment transactions
    vendor_id = db.Column(
        db.Integer,
        db.ForeignKey('vendors.id', name='fk_loans_vendor_id_vendors'),
        nullable=True,
    )

    # Weekend adjustment rule for payment dates: 'previous' (roll back to Friday),
    # 'next' (roll forward to Monday), or 'none' (leave as-is).
    weekend_adjustment = db.Column(db.String(10), nullable=True, default='none')

    # NULL = shared/joint, visible to the whole family. Set = private, visible only to that user.
    owner_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)

    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    
    # Relationships
    payments = db.relationship('LoanPayment', backref='loan', lazy=True)
    transactions = db.relationship('Transaction', backref='loan', lazy=True)
    default_payment_account = db.relationship('Account', foreign_keys=[default_payment_account_id])
    vendor = db.relationship('Vendor', foreign_keys=[vendor_id])
    term_changes = db.relationship('LoanTermChange', back_populates='loan',
                                   order_by='LoanTermChange.effective_date', lazy=True)
    owner = db.relationship('User', foreign_keys=[owner_id])

    @property
    def is_private(self):
        """True if this loan is restricted to a single family member."""
        return self.owner_id is not None
    
    def __repr__(self):
        return f'<Loan {self.name}: £{self.current_balance}>'
