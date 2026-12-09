from datetime import date
from decimal import Decimal, InvalidOperation

from dateutil.relativedelta import relativedelta

from extensions import db
from models.accounts import Account
from models.categories import Category
from models.credit_card_transactions import CreditCardTransaction
from models.credit_cards import CreditCard
from models.recurring_payments import RecurringPayment, RecurringPaymentPriceChange
from models.transactions import Transaction
from models.vendors import Vendor
from services.finance.payday_service import PaydayService
from services.finance.credit_card_statement_service import CreditCardStatementService
from utils import db_helpers
from utils.db_helpers import family_get, family_get_or_404, family_query


class RecurringPaymentService:
    FREQUENCIES = {
        'weekly': relativedelta(weeks=1),
        '4weekly': relativedelta(weeks=4),
        'monthly': relativedelta(months=1),
        'quarterly': relativedelta(months=3),
        'yearly': relativedelta(years=1),
    }
    PAYMENT_TYPES = (
        'Transfer', 'Direct Debit', 'Card Payment', 'BACS', 'Standing Order', 'Cash',
    )
    ANNUAL_OCCURRENCES = {
        'weekly': 52,
        '4weekly': 13,
        'monthly': 12,
        'quarterly': 4,
        'yearly': 1,
    }

    @staticmethod
    def get_summary(recurring_payment):
        if recurring_payment.account_id:
            date_attribute = 'transaction_date'
            transactions = family_query(Transaction).filter_by(
                recurring_payment_id=recurring_payment.id
            ).order_by(Transaction.transaction_date.desc(), Transaction.id.desc()).all()
        else:
            date_attribute = 'date'
            transactions = family_query(CreditCardTransaction).filter_by(
                recurring_payment_id=recurring_payment.id
            ).order_by(CreditCardTransaction.date.desc(), CreditCardTransaction.id.desc()).all()

        paid_transactions = [
            transaction for transaction in transactions if transaction.is_paid
        ]
        pending_transactions = [
            transaction for transaction in transactions if not transaction.is_paid
        ]
        latest_paid = paid_transactions[0] if paid_transactions else None
        current_amount = RecurringPaymentService._amount_for_date(
            recurring_payment, date.today()
        )
        effective_price_change = max(
            (
                change for change in recurring_payment.price_changes
                if change.effective_date <= date.today()
            ),
            key=lambda change: (change.effective_date, change.id),
            default=None,
        )
        upcoming_price_change = min(
            (
                change for change in recurring_payment.price_changes
                if change.effective_date > date.today()
            ),
            key=lambda change: (change.effective_date, change.id),
            default=None,
        )
        annual_cost = (
            abs(current_amount)
            * RecurringPaymentService.ANNUAL_OCCURRENCES[recurring_payment.frequency]
        )
        return {
            'pending_count': len(pending_transactions),
            'paid_count': len(paid_transactions),
            'next_date': min(
                (
                    getattr(transaction, date_attribute)
                    for transaction in pending_transactions
                ),
                default=None,
            ),
            'annual_cost': annual_cost,
            'current_amount': abs(current_amount),
            'current_price_reason': (
                effective_price_change.note if effective_price_change else None
            ),
            'upcoming_price_change': upcoming_price_change,
            'last_paid_amount': abs(latest_paid.amount) if latest_paid else None,
            'amount_changed': (
                latest_paid is not None
                and abs(latest_paid.amount) != abs(current_amount)
            ),
        }

    @staticmethod
    def get_schedule(recurring_payment):
        """Return (past, upcoming) occurrences: newest-first and soonest-first."""
        bank_rows = family_query(Transaction).filter_by(
            recurring_payment_id=recurring_payment.id
        ).all()
        card_rows = family_query(CreditCardTransaction).filter_by(
            recurring_payment_id=recurring_payment.id
        ).all()
        rows = [(transaction, transaction.transaction_date) for transaction in bank_rows]
        rows.extend((transaction, transaction.date) for transaction in card_rows)
        today = date.today()
        entries = [
            {
                'date': transaction_date,
                'amount': abs(transaction.amount),
                'is_paid': bool(transaction.is_paid),
                'is_fixed': bool(transaction.is_fixed),
            }
            for transaction, transaction_date in rows
        ]
        past = sorted(
            (e for e in entries if e['is_paid'] or e['date'] < today),
            key=lambda e: e['date'], reverse=True,
        )
        upcoming = sorted(
            (e for e in entries if not e['is_paid'] and e['date'] >= today),
            key=lambda e: e['date'],
        )
        return past, upcoming

    @staticmethod
    def _amount_for_date(
        recurring_payment,
        charge_date,
        excluded_change_id=None,
        change_override=None,
    ):
        changes = [
            (change.effective_date, change.id, change.amount)
            for change in recurring_payment.price_changes
            if change.id != excluded_change_id
        ]
        if change_override:
            changes.append((
                change_override['effective_date'],
                change_override.get('id') or 0,
                change_override['amount'],
            ))
        applicable = [
            change for change in changes if change[0] <= charge_date
        ]
        return max(applicable, default=(None, None, recurring_payment.amount))[2]

    @staticmethod
    def _parse_price_change(data):
        try:
            amount = Decimal(str(data.get('amount', '')).strip())
        except (InvalidOperation, ValueError):
            raise ValueError('Enter a valid charge amount') from None
        if not amount.is_finite() or amount <= 0:
            raise ValueError('Charge amount must be greater than zero')
        if amount > Decimal('99999999.99'):
            raise ValueError('Charge amount cannot exceed £99,999,999.99')
        if amount != amount.quantize(Decimal('0.01')):
            raise ValueError('Enter a charge amount with no more than two decimal places')

        try:
            effective_date = date.fromisoformat(data.get('effective_date', ''))
        except (TypeError, ValueError):
            raise ValueError('Enter a valid effective date') from None

        note = (data.get('note') or '').strip()
        if not note:
            raise ValueError('Enter a reason for the price change')
        if len(note) > 255:
            raise ValueError('The reason must be 255 characters or fewer')
        return {
            'amount': -amount,
            'effective_date': effective_date,
            'note': note,
        }

    @staticmethod
    def preview_price_change(recurring_payment_id, data, today=None, change_id=None):
        recurring_payment = family_get_or_404(RecurringPayment, recurring_payment_id)
        values = RecurringPaymentService._parse_price_change(data)
        today = today or date.today()
        if values['effective_date'] < today:
            raise ValueError('The effective date must be today or a future date')
        if values['effective_date'] < recurring_payment.start_date:
            raise ValueError('The effective date cannot be before the recurring payment start date')
        if recurring_payment.end_date and values['effective_date'] > recurring_payment.end_date:
            raise ValueError('The effective date cannot be after the recurring payment end date')
        existing_change = (
            family_get_or_404(RecurringPaymentPriceChange, change_id)
            if change_id is not None
            else None
        )
        if existing_change and existing_change.recurring_payment_id != recurring_payment.id:
            raise ValueError('Select a price change for this recurring payment')
        if existing_change and existing_change.effective_date < today:
            raise ValueError('Past price changes cannot be edited')
        duplicate_query = family_query(RecurringPaymentPriceChange).filter_by(
            recurring_payment_id=recurring_payment.id,
            effective_date=values['effective_date'],
        )
        if existing_change:
            duplicate_query = duplicate_query.filter(
                RecurringPaymentPriceChange.id != existing_change.id
            )
        if duplicate_query.first():
            raise ValueError('A price change is already scheduled for that date')

        if recurring_payment.account_id:
            transactions = family_query(Transaction).filter_by(
                recurring_payment_id=recurring_payment.id
            ).all()
        else:
            transactions = family_query(CreditCardTransaction).filter_by(
                recurring_payment_id=recurring_payment.id
            ).all()

        occurrence_date = RecurringPaymentService._occurrence_date
        paid_or_fixed_dates = {
            occurrence_date(transaction)
            for transaction in transactions
            if transaction.is_paid or transaction.is_fixed
        }
        pending_by_date = {
            occurrence_date(transaction): transaction
            for transaction in transactions
            if not transaction.is_paid and not transaction.is_fixed
        }
        if recurring_payment.is_active:
            eligible_dates = set(RecurringPaymentService._scheduled_dates(
                recurring_payment, today, paid_or_fixed_dates
            ))
        else:
            eligible_dates = set(pending_by_date)
        change_start_date = min(
            values['effective_date'],
            existing_change.effective_date if existing_change else values['effective_date'],
        )
        override = {
            'id': existing_change.id if existing_change else None,
            'effective_date': values['effective_date'],
            'amount': values['amount'],
        }
        affected_dates = sorted(
            charge_date
            for charge_date in eligible_dates
            if charge_date >= max(today, change_start_date)
            and charge_date not in paid_or_fixed_dates
        )
        changes = []
        for charge_date in affected_dates:
            old_amount = abs(
                pending_by_date[charge_date].amount
                if charge_date in pending_by_date
                else RecurringPaymentService._amount_for_date(recurring_payment, charge_date)
            )
            new_amount = abs(
                RecurringPaymentService._amount_for_date(
                    recurring_payment,
                    charge_date,
                    excluded_change_id=(
                        existing_change.id if existing_change else None
                    ),
                    change_override=override,
                )
            )
            if old_amount != new_amount:
                changes.append({
                    'date': charge_date,
                    'old_amount': old_amount,
                    'new_amount': new_amount,
                })
        return {
            'recurring_payment': recurring_payment,
            'existing_change': existing_change,
            'values': values,
            'changes': changes,
            'existing_count': sum(
                change['date'] in pending_by_date for change in changes
            ),
            'new_count': sum(
                change['date'] not in pending_by_date for change in changes
            ),
        }

    @staticmethod
    def apply_price_change(recurring_payment_id, data, today=None, change_id=None):
        preview = RecurringPaymentService.preview_price_change(
            recurring_payment_id, data, today, change_id
        )
        recurring_payment = preview['recurring_payment']
        values = preview['values']
        change = preview['existing_change']
        if change is None:
            change = RecurringPaymentPriceChange(
                family_id=recurring_payment.family_id,
                recurring_payment_id=recurring_payment.id,
                amount=values['amount'],
                effective_date=values['effective_date'],
                note=values['note'] or None,
            )
            db.session.add(change)
        else:
            change.amount = values['amount']
            change.effective_date = values['effective_date']
            change.note = values['note'] or None
        db.session.flush()
        db.session.expire(recurring_payment, ['price_changes'])
        RecurringPaymentService.sync_pending(recurring_payment, today=today)
        preview['change'] = change
        return preview

    @staticmethod
    def _parse_data(data):
        name = (data.get('name') or '').strip()
        if not name:
            raise ValueError('Recurring payment name is required')

        try:
            amount = Decimal(str(data.get('amount', '')).strip())
        except (InvalidOperation, ValueError):
            raise ValueError('Enter a valid recurring payment amount') from None
        if not amount.is_finite() or amount <= 0:
            raise ValueError('Recurring payment amount must be greater than zero')

        frequency = data.get('frequency')
        if frequency not in RecurringPaymentService.FREQUENCIES:
            raise ValueError('Select a valid recurring payment frequency')
        weekend_adjustment = PaydayService.validate_weekend_adjustment(
            data.get('weekend_adjustment', 'none')
        )

        try:
            start_date = date.fromisoformat(data.get('start_date', ''))
            end_date = (
                date.fromisoformat(data['end_date'])
                if data.get('end_date')
                else None
            )
        except ValueError:
            raise ValueError('Enter valid recurring payment dates') from None
        if end_date and end_date < start_date:
            raise ValueError('End date cannot be before the start date')

        try:
            horizon_years = int(data.get('horizon_years', '1'))
        except (ValueError, TypeError):
            raise ValueError('Choose a planning horizon from 1 to 5 years') from None
        if horizon_years not in range(1, 6):
            raise ValueError('Choose a planning horizon from 1 to 5 years')

        target_type = data.get('target_type')
        if target_type == 'bank':
            account = family_get(Account, data.get('account_id', type=int))
            category = family_get(Category, data.get('category_id', type=int))
            if not account or not account.is_active or not category:
                raise ValueError('Select a valid account and category')
            card = None
        elif target_type == 'credit_card':
            card = family_get(CreditCard, data.get('credit_card_id', type=int))
            if not card or not card.is_active:
                raise ValueError('Select a valid credit card')
            account = None
            category_id = data.get('category_id', type=int)
            category = family_get(Category, category_id) if category_id else None
            if category_id and not category:
                raise ValueError('Select a valid category')
        else:
            raise ValueError('Select a bank account or credit card')

        vendor_id = data.get('vendor_id', type=int)
        vendor = family_get(Vendor, vendor_id) if vendor_id else None
        if vendor_id and not vendor:
            raise ValueError('Select a valid vendor')

        assigned_to = (data.get('assigned_to') or '').strip() or None
        if assigned_to and len(assigned_to) > 100:
            raise ValueError('Assigned to must be no more than 100 characters')
        payment_type = (data.get('payment_type') or '').strip() or None
        if payment_type and card:
            raise ValueError('Payment type is only available for bank account charges')
        if payment_type and payment_type not in RecurringPaymentService.PAYMENT_TYPES:
            raise ValueError('Select a valid payment type')

        return {
            'name': name,
            'assigned_to': assigned_to,
            'payment_type': payment_type,
            'amount': -amount,
            'frequency': frequency,
            'weekend_adjustment': weekend_adjustment,
            'start_date': start_date,
            'end_date': end_date,
            'horizon_years': horizon_years,
            'account': account,
            'credit_card': card,
            'category': category,
            'vendor': vendor,
        }

    @staticmethod
    def create(data):
        values = RecurringPaymentService._parse_data(data)
        recurring_payment = RecurringPayment(
            family_id=db_helpers.get_family_id(),
            name=values['name'],
            assigned_to=values['assigned_to'],
            payment_type=values['payment_type'],
            amount=values['amount'],
            frequency=values['frequency'],
            weekend_adjustment=values['weekend_adjustment'],
            start_date=values['start_date'],
            end_date=values['end_date'],
            horizon_years=values['horizon_years'],
            account_id=values['account'].id if values['account'] else None,
            credit_card_id=values['credit_card'].id if values['credit_card'] else None,
            category_id=values['category'].id if values['category'] else None,
            vendor_id=values['vendor'].id if values['vendor'] else None,
        )
        db.session.add(recurring_payment)
        db.session.flush()
        RecurringPaymentService.sync_pending(recurring_payment, values)
        return recurring_payment

    @staticmethod
    def update(recurring_payment_id, data):
        recurring_payment = family_get_or_404(RecurringPayment, recurring_payment_id)
        values = RecurringPaymentService._parse_data(data)
        values['clear_assigned_to'] = (
            recurring_payment.assigned_to is not None and values['assigned_to'] is None
        )
        values['clear_payment_type'] = (
            recurring_payment.payment_type is not None and values['payment_type'] is None
        )
        values['amount'] = recurring_payment.amount
        new_account_id = values['account'].id if values['account'] else None
        new_card_id = values['credit_card'].id if values['credit_card'] else None
        if (
            recurring_payment.account_id != new_account_id
            or recurring_payment.credit_card_id != new_card_id
        ):
            RecurringPaymentService._remove_pending(recurring_payment)
        recurring_payment.name = values['name']
        recurring_payment.assigned_to = values['assigned_to']
        recurring_payment.payment_type = values['payment_type']
        recurring_payment.amount = values['amount']
        recurring_payment.frequency = values['frequency']
        recurring_payment.weekend_adjustment = values['weekend_adjustment']
        recurring_payment.start_date = values['start_date']
        recurring_payment.end_date = values['end_date']
        recurring_payment.horizon_years = values['horizon_years']
        recurring_payment.account_id = values['account'].id if values['account'] else None
        recurring_payment.credit_card_id = (
            values['credit_card'].id if values['credit_card'] else None
        )
        recurring_payment.category_id = values['category'].id if values['category'] else None
        recurring_payment.vendor_id = values['vendor'].id if values['vendor'] else None
        RecurringPaymentService.sync_pending(recurring_payment, values)
        return recurring_payment

    @staticmethod
    def _scheduled_dates(recurring_payment, today, protected_dates=()):
        horizon_end = today + relativedelta(years=recurring_payment.horizon_years)
        last_date = min(
            (d for d in (horizon_end, recurring_payment.end_date) if d is not None),
            default=horizon_end,
        )
        interval = RecurringPaymentService.FREQUENCIES[recurring_payment.frequency]
        occurrence = 0
        while True:
            planned_date = recurring_payment.start_date + occurrence * interval
            if planned_date > last_date:
                break
            adjusted_date = PaydayService.adjust_transaction_date(
                planned_date, recurring_payment.weekend_adjustment or 'none'
            )
            # A paid/fixed occurrence stays protected even after changing policy.
            protected = protected_dates and any(
                PaydayService.adjust_transaction_date(planned_date, policy)
                in protected_dates
                for policy in ('none', 'next', 'previous')
            )
            if adjusted_date >= today and not protected:
                yield adjusted_date
            occurrence += 1

    @staticmethod
    def sync_pending(recurring_payment, values=None, today=None):
        today = today or date.today()
        values = values or {
            'account': recurring_payment.account,
            'credit_card': recurring_payment.credit_card,
            'category': recurring_payment.category,
            'vendor': recurring_payment.vendor,
            'amount': recurring_payment.amount,
        }
        if recurring_payment.account_id:
            transactions = family_query(Transaction).filter_by(
                recurring_payment_id=recurring_payment.id,
                account_id=recurring_payment.account_id,
                is_paid=False,
            ).all()
            RecurringPaymentService._sync_bank_transactions(
                recurring_payment,
                transactions,
                values,
                today,
                create_missing=recurring_payment.is_active,
            )
            Transaction.recalculate_account_balance(recurring_payment.account_id)
        else:
            transactions = family_query(CreditCardTransaction).filter_by(
                recurring_payment_id=recurring_payment.id,
                credit_card_id=recurring_payment.credit_card_id,
                is_paid=False,
            ).all()
            RecurringPaymentService._sync_card_transactions(
                recurring_payment,
                transactions,
                values,
                today,
                create_missing=recurring_payment.is_active,
            )
            CreditCardStatementService.refresh_after_changes([recurring_payment.credit_card_id])

    @staticmethod
    def _sync_transaction_metadata(transaction, recurring_payment, values):
        # An unset rule must not erase metadata entered on existing transactions.
        if recurring_payment.assigned_to is not None or values.get('clear_assigned_to'):
            transaction.assigned_to = recurring_payment.assigned_to
        if isinstance(transaction, Transaction) and (
            recurring_payment.payment_type is not None or values.get('clear_payment_type')
        ):
            transaction.payment_type = recurring_payment.payment_type

    @staticmethod
    def _occurrence_date(transaction):
        if transaction.recurring_occurrence_date:
            return transaction.recurring_occurrence_date
        if isinstance(transaction, Transaction):
            return transaction.transaction_date
        return transaction.date

    @staticmethod
    def _sync_bank_transactions(
        recurring_payment, transactions, values, today, create_missing
    ):
        occurrence_date = RecurringPaymentService._occurrence_date
        paid_dates = {
            occurrence_date(transaction)
            for transaction in family_query(Transaction).filter_by(
                recurring_payment_id=recurring_payment.id,
                account_id=recurring_payment.account_id,
            ).filter(
                db.or_(Transaction.is_paid.is_(True), Transaction.is_fixed.is_(True))
            ).all()
        }
        dates = set(RecurringPaymentService._scheduled_dates(
            recurring_payment, today, paid_dates
        ))
        pending_by_date = {}
        for transaction in transactions:
            scheduled_date = occurrence_date(transaction)
            if scheduled_date < today:
                if not transaction.is_fixed:
                    transaction.category_id = recurring_payment.category_id
                    transaction.vendor_id = recurring_payment.vendor_id
                    transaction.description = recurring_payment.name
                    RecurringPaymentService._sync_transaction_metadata(
                        transaction, recurring_payment, values
                    )
                    transaction.amount = RecurringPaymentService._amount_for_date(
                        recurring_payment, scheduled_date
                    )
                continue
            if scheduled_date in pending_by_date:
                if transaction.is_fixed:
                    current = pending_by_date[scheduled_date]
                    if not current.is_fixed:
                        db.session.delete(current)
                        pending_by_date[scheduled_date] = transaction
                else:
                    db.session.delete(transaction)
            else:
                pending_by_date[scheduled_date] = transaction

        for scheduled_date in set(pending_by_date) - dates:
            if not pending_by_date[scheduled_date].is_fixed:
                db.session.delete(pending_by_date[scheduled_date])

        for scheduled_date in sorted(dates - paid_dates):
            transaction = pending_by_date.get(scheduled_date)
            if transaction is None:
                if not create_missing:
                    continue
                transaction = Transaction(
                    family_id=recurring_payment.family_id,
                    recurring_payment_id=recurring_payment.id,
                    account_id=recurring_payment.account_id,
                    transaction_date=scheduled_date,
                    amount=RecurringPaymentService._amount_for_date(
                        recurring_payment, scheduled_date
                    ),
                    is_paid=False,
                )
                db.session.add(transaction)
            transaction.recurring_occurrence_date = scheduled_date
            if transaction.is_fixed:
                continue
            transaction.category_id = recurring_payment.category_id
            transaction.vendor_id = recurring_payment.vendor_id
            transaction.description = recurring_payment.name
            RecurringPaymentService._sync_transaction_metadata(
                transaction, recurring_payment, values
            )
            transaction.amount = RecurringPaymentService._amount_for_date(
                recurring_payment, scheduled_date
            )
            transaction.is_paid = False
            # Derived fields follow the actual (possibly user-moved) date.
            actual_date = transaction.transaction_date
            transaction.year_month = actual_date.strftime('%Y-%m')
            transaction.week_year = (
                f'{actual_date.isocalendar()[1]:02d}-{actual_date.year}'
            )
            transaction.day_name = actual_date.strftime('%a')
            transaction.payday_period = PaydayService.get_period_for_date(actual_date)

    @staticmethod
    def _sync_card_transactions(
        recurring_payment, transactions, values, today, create_missing
    ):
        occurrence_date = RecurringPaymentService._occurrence_date
        paid_dates = {
            occurrence_date(transaction)
            for transaction in family_query(CreditCardTransaction).filter_by(
                recurring_payment_id=recurring_payment.id,
                credit_card_id=recurring_payment.credit_card_id,
            ).filter(
                db.or_(
                    CreditCardTransaction.is_paid.is_(True),
                    CreditCardTransaction.is_fixed.is_(True),
                )
            ).all()
        }
        dates = set(RecurringPaymentService._scheduled_dates(
            recurring_payment, today, paid_dates
        ))
        pending_by_date = {}
        for transaction in transactions:
            scheduled_date = occurrence_date(transaction)
            if scheduled_date < today:
                if not transaction.is_fixed:
                    category = values['category']
                    vendor = values['vendor']
                    transaction.category_id = recurring_payment.category_id
                    transaction.vendor_id = recurring_payment.vendor_id
                    transaction.head_budget = category.head_budget if category else None
                    transaction.sub_budget = category.sub_budget if category else None
                    transaction.item = recurring_payment.name
                    RecurringPaymentService._sync_transaction_metadata(
                        transaction, recurring_payment, values
                    )
                    transaction.amount = RecurringPaymentService._amount_for_date(
                        recurring_payment, scheduled_date
                    )
                continue
            if scheduled_date in pending_by_date:
                if transaction.is_fixed:
                    current = pending_by_date[scheduled_date]
                    if not current.is_fixed:
                        db.session.delete(current)
                        pending_by_date[scheduled_date] = transaction
                else:
                    db.session.delete(transaction)
            else:
                pending_by_date[scheduled_date] = transaction

        for scheduled_date in set(pending_by_date) - dates:
            if not pending_by_date[scheduled_date].is_fixed:
                db.session.delete(pending_by_date[scheduled_date])

        category = values['category']
        vendor = values['vendor']
        for scheduled_date in sorted(dates - paid_dates):
            transaction = pending_by_date.get(scheduled_date)
            if transaction is None:
                if not create_missing:
                    continue
                transaction = CreditCardTransaction(
                    family_id=recurring_payment.family_id,
                    recurring_payment_id=recurring_payment.id,
                    credit_card_id=recurring_payment.credit_card_id,
                    date=scheduled_date,
                    amount=RecurringPaymentService._amount_for_date(
                        recurring_payment, scheduled_date
                    ),
                    transaction_type='Purchase',
                    is_paid=False,
                )
                db.session.add(transaction)
            transaction.recurring_occurrence_date = scheduled_date
            if transaction.is_fixed:
                continue
            transaction.category_id = recurring_payment.category_id
            transaction.vendor_id = recurring_payment.vendor_id
            # Derived fields follow the actual (possibly user-moved) date.
            actual_date = transaction.date
            transaction.day_name = actual_date.strftime('%A')
            transaction.week = (
                f'{actual_date.isocalendar()[1]:02d}-{actual_date.year}'
            )
            transaction.month = actual_date.strftime('%Y-%m')
            transaction.head_budget = category.head_budget if category else None
            transaction.sub_budget = category.sub_budget if category else None
            transaction.item = recurring_payment.name
            RecurringPaymentService._sync_transaction_metadata(
                transaction, recurring_payment, values
            )
            transaction.vendor_id = vendor.id if vendor else None
            transaction.amount = RecurringPaymentService._amount_for_date(
                recurring_payment, scheduled_date
            )
            transaction.transaction_type = 'Purchase'
            transaction.is_paid = False

    @staticmethod
    def set_active(recurring_payment_id, is_active):
        recurring_payment = family_get_or_404(RecurringPayment, recurring_payment_id)
        recurring_payment.is_active = is_active
        if is_active:
            RecurringPaymentService.sync_pending(recurring_payment)
        return recurring_payment

    @staticmethod
    def _remove_pending(recurring_payment):
        pending_bank = family_query(Transaction).filter_by(
            recurring_payment_id=recurring_payment.id, is_paid=False
        ).all()
        pending_card = family_query(CreditCardTransaction).filter_by(
            recurring_payment_id=recurring_payment.id, is_paid=False
        ).all()
        account_ids = {transaction.account_id for transaction in pending_bank}
        card_ids = {transaction.credit_card_id for transaction in pending_card}
        if recurring_payment.account_id:
            account_ids.add(recurring_payment.account_id)
        if recurring_payment.credit_card_id:
            card_ids.add(recurring_payment.credit_card_id)
        for transaction in pending_bank + pending_card:
            db.session.delete(transaction)
        for account_id in account_ids:
            if account_id:
                Transaction.recalculate_account_balance(account_id)
        for card_id in card_ids:
            if card_id:
                CreditCardStatementService.refresh_after_changes([card_id])

    @staticmethod
    def cancel(recurring_payment_id):
        recurring_payment = family_get_or_404(RecurringPayment, recurring_payment_id)
        RecurringPaymentService._remove_pending(recurring_payment)
        recurring_payment.is_active = False
        return recurring_payment
