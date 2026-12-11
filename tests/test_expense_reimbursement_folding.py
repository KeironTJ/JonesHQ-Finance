from datetime import date
from decimal import Decimal

from extensions import db
from models.accounts import Account
from models.expenses import Expense
from models.transactions import Transaction
from services.finance.expense_reimbursement_group_service import ExpenseReimbursementGroupService
from services.finance.expense_service import ExpenseService
from services.finance.expense_sync_service import ExpenseSyncService
from services.finance.income_service import IncomeService


def _make_account(family):
    account = Account(family_id=family.id, name='Main', account_type='Current')
    db.session.add(account)
    db.session.commit()
    return account


def test_folded_expense_is_not_reimbursed_until_payslip_is_paid(app, family, monkeypatch):
    monkeypatch.setattr('utils.db_helpers.get_family_id', lambda: family.id)
    account = _make_account(family)

    recurring = IncomeService.create_recurring_income({
        'person': 'Keiron',
        'start_date': '2026-04-01',
        'pay_day': '15',
        'gross_annual': '30000',
        'tax_code': '1257L',
        'deposit_account_id': str(account.id),
        'auto_create_transaction': 'on',
        'source': 'Acme Ltd',
    })
    ExpenseReimbursementGroupService.set_folding_for_recurring_income(recurring.id, True)
    group = ExpenseReimbursementGroupService.get_folded_group_for_recurring_income(recurring.id)

    income = IncomeService.create_income_record(
        person='Keiron', pay_date=date(2026, 4, 15), gross_annual=Decimal('30000'),
        tax_code='1257L', deposit_account_id=account.id, create_transaction=True,
        recurring_income_id=recurring.id,
    )
    assert income.is_paid is False

    expense = ExpenseService.create_expense({
        'date': '2026-04-10',
        'description': 'Client lunch',
        'expense_type': 'Food',
        'account_id': str(account.id),
        'total_cost': '25.00',
        'reimbursement_group_id': str(group.id),
    })

    ExpenseSyncService.reconcile_monthly_reimbursements()
    db.session.refresh(expense)
    assert expense.reimbursed is False, "expense must not be marked reimbursed before the payslip is paid"

    income.is_paid = True
    db.session.commit()
    IncomeService._sync_folded_expenses(income)
    db.session.refresh(expense)
    assert expense.reimbursed is True

    income.is_paid = False
    db.session.commit()
    IncomeService._sync_folded_expenses(income)
    db.session.refresh(expense)
    assert expense.reimbursed is False, "unmarking the payslip as paid should un-reimburse its folded expenses"


def test_expense_reassigned_to_earlier_period_folds_into_that_payslip(app, family, monkeypatch):
    """Expenses after the cutoff moved back to the old job's final period (e.g. when
    the job ends) must be folded into that payslip, not dropped from every period."""
    from models.settings import Settings
    from services.finance.payday_service import PaydayService

    monkeypatch.setattr('utils.db_helpers.get_family_id', lambda: family.id)
    Settings.set_value('expenses.cutoff_day', 15, setting_type='int')
    account = _make_account(family)

    recurring = IncomeService.create_recurring_income({
        'person': 'Keiron',
        'start_date': '2026-10-01',
        'end_date': '2026-12-31',
        'pay_day': '15',
        'gross_annual': '30000',
        'tax_code': '1257L',
        'deposit_account_id': str(account.id),
        'auto_create_transaction': 'on',
        'source': 'Old Job Ltd',
    })
    ExpenseReimbursementGroupService.set_folding_for_recurring_income(recurring.id, True)
    group = ExpenseReimbursementGroupService.get_folded_group_for_recurring_income(recurring.id)

    pay_date = date(2026, 12, 15)
    assert PaydayService.get_period_for_date(pay_date) == '2026-12'
    income = IncomeService.create_income_record(
        person='Keiron', pay_date=pay_date, gross_annual=Decimal('30000'),
        tax_code='1257L', deposit_account_id=account.id, create_transaction=True,
        recurring_income_id=recurring.id,
    )

    _, after_cutoff = (
        ExpenseService.create_expense({
            'date': expense_date,
            'description': 'Mileage',
            'expense_type': 'Fuel',
            'account_id': str(account.id),
            'total_cost': '50.00',
            'reimbursement_group_id': str(group.id),
        })
        for expense_date in ('2026-12-01', '2026-12-22')
    )
    ExpenseService.set_period(after_cutoff.id, '2026-12')

    ExpenseSyncService.reconcile_monthly_reimbursements()

    db.session.refresh(income)
    db.session.refresh(after_cutoff)
    assert income.expense_reimbursement_total == Decimal('100.00')
    assert after_cutoff.income_id == income.id
    assert db.session.get(Transaction, income.transaction_id).amount == income.take_home + Decimal('100.00')

    ExpenseService.set_period(after_cutoff.id, '2027-01')
    ExpenseSyncService.reconcile_monthly_reimbursements()

    db.session.refresh(income)
    db.session.refresh(after_cutoff)
    assert income.expense_reimbursement_total == Decimal('50.00')
    assert after_cutoff.income_id is None
