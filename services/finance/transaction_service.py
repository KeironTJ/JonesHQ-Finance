from datetime import datetime
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from extensions import db
from models.transactions import Transaction
from models.transaction_splits import TransactionSplit
from models.credit_card_transactions import CreditCardTransaction
from models.expenses import Expense
from models.loan_payments import LoanPayment
from models.accounts import Account
from models.categories import Category
from models.vendors import Vendor
from models.credit_cards import CreditCard
from models.loans import Loan
from services.finance.payday_service import PaydayService
from services.finance.credit_card_statement_service import CreditCardStatementService
from services.finance.credit_card_payment_sync_service import CreditCardPaymentSyncService
from services.finance.transaction_split_service import TransactionSplitService
from utils import db_helpers
from utils.db_helpers import family_get, family_get_or_404, family_query


class TransactionService:
    @staticmethod
    def get_consolidated_data(start_date=None, end_date=None, category_id=None,
                               source=None, payday_period=None, is_paid_filter=None):
        period_start = period_end = None
        if payday_period:
            try:
                year, month = map(int, payday_period.split('-'))
                period_start, period_end, _ = PaydayService.get_payday_period(year, month)
            except (ValueError, AttributeError):
                payday_period = None

        transactions = []
        def paid_filter(query, model):
            if is_paid_filter == 'paid':
                return query.filter(model.is_paid.is_(True))
            if is_paid_filter == 'pending':
                return query.filter(model.is_paid.is_(False))
            return query

        if not source or source in ('all', 'bank'):
            query = family_query(Transaction)
            if payday_period:
                query = query.filter(Transaction.payday_period == payday_period)
            else:
                if start_date:
                    query = query.filter(Transaction.transaction_date >= datetime.strptime(start_date, '%Y-%m-%d').date())
                if end_date:
                    query = query.filter(Transaction.transaction_date <= datetime.strptime(end_date, '%Y-%m-%d').date())
            if category_id:
                query = query.filter(db.or_(
                    Transaction.category_id == category_id,
                    Transaction.splits.any(TransactionSplit.category_id == category_id),
                ))
            for txn in paid_filter(query, Transaction).all():
                transactions.append({
                    'id': f'bank_{txn.id}', 'raw_id': txn.id, 'source': 'Bank Account',
                    'source_type': 'bank', 'source_id': txn.account_id,
                    'source_name': txn.account.name if txn.account else 'Unknown',
                    'date': txn.transaction_date, 'description': txn.description,
                    'category': TransactionService._category_label(txn, txn.category),
                    'amount': float(txn.amount),
                    'balance': float(txn.running_balance) if txn.running_balance else None,
                    'vendor': txn.vendor.name if txn.vendor else '',
                    'type': 'Income' if txn.amount > 0 else 'Expense', 'is_paid': txn.is_paid,
                })

        if not source or source in ('all', 'credit_card'):
            query = family_query(CreditCardTransaction)
            cc_start = period_start if payday_period else (datetime.strptime(start_date, '%Y-%m-%d').date() if start_date else None)
            cc_end = period_end if payday_period else (datetime.strptime(end_date, '%Y-%m-%d').date() if end_date else None)
            if cc_start:
                query = query.filter(CreditCardTransaction.date >= cc_start)
            if cc_end:
                query = query.filter(CreditCardTransaction.date <= cc_end)
            if category_id:
                query = query.filter(db.or_(
                    CreditCardTransaction.category_id == category_id,
                    CreditCardTransaction.splits.any(TransactionSplit.category_id == category_id),
                ))
            for txn in paid_filter(query, CreditCardTransaction).all():
                transactions.append({
                    'id': f'cc_{txn.id}', 'raw_id': txn.id, 'source': 'Credit Card',
                    'source_type': 'credit_card', 'source_id': txn.credit_card_id,
                    'source_name': txn.credit_card.card_name if txn.credit_card else 'Unknown',
                    'date': txn.date, 'description': txn.item,
                    'category': TransactionService._category_label(txn, txn.category),
                    'amount': float(txn.amount),
                    'balance': float(txn.balance) if txn.balance else None,
                    'vendor': '', 'type': txn.transaction_type, 'is_paid': txn.is_paid,
                })

        if not source or source in ('all', 'loan'):
            query = family_query(LoanPayment)
            loan_start = period_start if payday_period else (datetime.strptime(start_date, '%Y-%m-%d').date() if start_date else None)
            loan_end = period_end if payday_period else (datetime.strptime(end_date, '%Y-%m-%d').date() if end_date else None)
            if loan_start:
                query = query.filter(LoanPayment.date >= loan_start)
            if loan_end:
                query = query.filter(LoanPayment.date <= loan_end)
            for txn in paid_filter(query, LoanPayment).all():
                transactions.append({
                    'id': f'loan_{txn.id}', 'raw_id': txn.id, 'source': 'Loan',
                    'source_type': 'loan', 'source_id': txn.loan_id,
                    'source_name': txn.loan.name if txn.loan else 'Unknown',
                    'date': txn.date,
                    'description': f'Payment (Principal: £{txn.amount_paid_off:.2f}, Interest: £{txn.interest_charge:.2f})',
                    'category': 'Loans > Payment', 'amount': float(txn.payment_amount),
                    'balance': float(txn.closing_balance) if txn.closing_balance else None,
                    'vendor': '', 'type': 'Loan Payment', 'is_paid': txn.is_paid,
                })

        transactions.sort(key=lambda item: item['date'], reverse=True)
        inflows = sum(item['amount'] for item in transactions if item['amount'] > 0)
        outflows = sum(abs(item['amount']) for item in transactions if item['amount'] < 0)
        min_date = family_query(Transaction).with_entities(db.func.min(Transaction.transaction_date)).scalar()
        max_date = family_query(Transaction).with_entities(db.func.max(Transaction.transaction_date)).scalar()
        if min_date and max_date:
            months = (max_date.year - min_date.year) * 12 + max_date.month - min_date.month + 2
            periods = PaydayService.get_recent_periods(
                num_periods=months, include_future=False,
                start_year=min_date.year, start_month=min_date.month
            )
        else:
            periods = PaydayService.get_recent_periods(num_periods=24, include_future=True)
        previous = next_period = None
        if payday_period:
            year, month = map(int, payday_period.split('-'))
            previous = PaydayService.get_payday_period(year - (month == 1), 12 if month == 1 else month - 1)[2]
            next_period = PaydayService.get_payday_period(year + (month == 12), 1 if month == 12 else month + 1)[2]
        return {
            'transactions': transactions,
            'total_inflows': inflows,
            'total_outflows': outflows,
            'net_position': inflows - outflows,
            'payday_periods': periods,
            'prev_payday_period': previous,
            'next_payday_period': next_period,
            'selected_payday_period': payday_period,
        }
    @staticmethod
    def _category_label(txn, category):
        if txn.splits:
            return f'Split ({len(txn.splits)} lines)'
        if category is not None:
            return f'{category.head_budget} > {category.sub_budget}'
        if getattr(txn, 'head_budget', None):
            return f'{txn.head_budget} > {txn.sub_budget}'
        return ''

    @staticmethod
    def _int_value(data, key):
        value = data.get(key)
        return int(value) if value not in (None, '') else None

    @staticmethod
    def _validate_family_references(account_id=None, category_id=None, vendor_id=None):
        references = (
            (Account, account_id, 'account'),
            (Category, category_id, 'category'),
            (Vendor, vendor_id, 'vendor'),
        )
        for model, record_id, label in references:
            if record_id is not None and not family_get(model, record_id):
                raise ValueError(f'Invalid {label} selected')

    @staticmethod
    def create_transactions(data):
        account_id = TransactionService._int_value(data, 'account_id')
        category_id = TransactionService._int_value(data, 'category_id')
        vendor_id = TransactionService._int_value(data, 'vendor_id')
        TransactionService._validate_family_references(
            account_id, category_id, vendor_id
        )
        transaction_date = datetime.strptime(
            data['transaction_date'], '%Y-%m-%d'
        ).date()
        is_recurring = data.get('is_recurring') == 'on'
        occurrences = int(data.get('occurrences') or 1) if is_recurring else 1
        if occurrences < 1:
            raise ValueError('Number of occurrences must be at least 1')

        frequency = data.get('frequency', 'monthly')
        if is_recurring:
            # Retain support for callers using the former checkbox API.
            default_adjustment = (
                'previous' if data.get('adjust_working_days') == 'on' else 'none'
            )
            weekend_adjustment = PaydayService.validate_weekend_adjustment(
                data.get('weekend_adjustment', default_adjustment)
            )
        else:
            weekend_adjustment = 'none'
        transactions = []
        amount = float(data['amount'])

        for occurrence in range(occurrences):
            current_date = transaction_date
            if occurrence:
                offsets = {
                    'weekly': {'weeks': occurrence},
                    '4weekly': {'weeks': occurrence * 4},
                    'monthly': {'months': occurrence},
                    'quarterly': {'months': occurrence * 3},
                    'yearly': {'years': occurrence},
                }
                current_date += relativedelta(**offsets.get(frequency, {}))
            current_date = PaydayService.adjust_transaction_date(
                current_date, weekend_adjustment
            )

            year_month = current_date.strftime('%Y-%m')
            week_year = f'{current_date.isocalendar()[1]:02d}-{current_date.year}'
            day_name = current_date.strftime('%a')
            payday_period = PaydayService.get_period_for_date(current_date)
            if occurrence == 0:
                # The form auto-fills these from the unadjusted date.
                if current_date == transaction_date:
                    year_month = data.get('year_month', '').strip() or year_month
                    week_year = data.get('week_year', '').strip() or week_year
                    day_name = data.get('day_name', '').strip() or day_name
                payday_period = (
                    data.get('payday_period_override', '').strip()
                    or payday_period
                )

            transactions.append(Transaction(
                family_id=db_helpers.get_family_id(),
                account_id=account_id,
                category_id=category_id,
                vendor_id=vendor_id,
                amount=amount,
                transaction_date=current_date,
                description=data.get('description', ''),
                item=data.get('item', ''),
                assigned_to=data.get('assigned_to', ''),
                payment_type=data.get('payment_type', ''),
                is_paid=data.get('is_paid') == '1',
                year_month=year_month,
                week_year=week_year,
                day_name=day_name,
                payday_period=payday_period,
            ))

        db.session.add_all(transactions)
        if TransactionSplitService.is_enabled(data):
            if len(transactions) > 1:
                raise ValueError('Recurring batches cannot be split. Create the first one, then split it.')
            TransactionSplitService.set_splits(transactions[0], TransactionSplitService.parse_lines(data))
        db.session.commit()
        return transactions

    @staticmethod
    def update_transaction(transaction_id, data):
        transaction = family_get_or_404(Transaction, transaction_id)
        account_id = TransactionService._int_value(data, 'account_id')
        category_id = TransactionService._int_value(data, 'category_id')
        vendor_id = TransactionService._int_value(data, 'vendor_id')
        TransactionService._validate_family_references(
            account_id, category_id, vendor_id
        )
        old_account_id = transaction.account_id
        old_amount = transaction.amount
        transaction.account_id = account_id
        if category_id is not None or not (
            transaction.splits or TransactionSplitService.is_enabled(data)
        ):
            transaction.category_id = category_id
        transaction.vendor_id = vendor_id
        transaction.amount = float(data.get('amount'))
        if transaction.recurring_payment_id and not transaction.recurring_occurrence_date:
            transaction.recurring_occurrence_date = transaction.transaction_date
        transaction.transaction_date = datetime.strptime(
            data.get('transaction_date'), '%Y-%m-%d'
        ).date()
        transaction.description = data.get('description', '')
        transaction.item = data.get('item', '')
        transaction.assigned_to = data.get('assigned_to', '')
        transaction.payment_type = data.get('payment_type', '')
        transaction.is_paid = data.get('is_paid') == '1'
        transaction.is_fixed = data.get('txn_fixed') == '1'

        transaction.year_month = data.get('year_month', '').strip() or transaction.transaction_date.strftime('%Y-%m')
        transaction.week_year = data.get('week_year', '').strip() or (
            f'{transaction.transaction_date.isocalendar()[1]:02d}-{transaction.transaction_date.year}'
        )
        transaction.day_name = data.get('day_name', '').strip() or transaction.transaction_date.strftime('%a')
        transaction.payday_period = data.get('payday_period_override', '').strip() or PaydayService.get_period_for_date(transaction.transaction_date)
        transaction.updated_at = datetime.now()
        TransactionSplitService.guard_amount_change(transaction, old_amount, data)
        TransactionSplitService.apply_from_form(transaction, data)

        linked_account_id = None
        if transaction.linked_transaction_id:
            linked_transaction = family_get(Transaction, transaction.linked_transaction_id)
            if linked_transaction:
                linked_account_id = linked_transaction.account_id
                linked_transaction.amount = -transaction.amount
                linked_transaction.transaction_date = transaction.transaction_date
                linked_transaction.item = transaction.item
                linked_transaction.is_paid = transaction.is_paid
                direction = 'from' if transaction.amount < 0 else 'to'
                account_name = transaction.account.name if transaction.account else 'Unknown'
                linked_transaction.description = f'Transfer {direction} {account_name}'
                linked_transaction.year_month = transaction.transaction_date.strftime('%Y-%m')
                linked_transaction.week_year = (
                    f'{transaction.transaction_date.isocalendar()[1]:02d}-{transaction.transaction_date.year}'
                )
                linked_transaction.day_name = transaction.transaction_date.strftime('%a')
                linked_transaction.payday_period = PaydayService.get_period_for_date(
                    transaction.transaction_date
                )
                linked_transaction.updated_at = datetime.now()

        if transaction.credit_card_id:
            CreditCardPaymentSyncService.sync_bank_transaction_to_payment(transaction)
        db.session.commit()
        return transaction, old_account_id, linked_account_id

    @staticmethod
    def _bank_transaction_references():
        from models.childcare import MonthlyChildcareSummary
        from models.fuel import FuelRecord
        from models.income import Income
        from models.mortgage_payments import MortgageSnapshot
        from models.plans import PlanItem

        return (
            (Expense, Expense.bank_transaction_id),
            (LoanPayment, LoanPayment.bank_transaction_id),
            (Income, Income.transaction_id),
            (FuelRecord, FuelRecord.linked_transaction_id),
            (PlanItem, PlanItem.transaction_id),
            (MortgageSnapshot, MortgageSnapshot.transaction_id),
            (MonthlyChildcareSummary, MonthlyChildcareSummary.transaction_id),
        )

    @staticmethod
    def _unlink(model, column, ids):
        if ids:
            model.query.filter(
                model.family_id == db_helpers.get_family_id(), column.in_(ids)
            ).update({column: None}, synchronize_session='fetch')

    @staticmethod
    def _delete_with_links(transactions):
        """Delete bank transactions with their transfer legs and card payments.

        Linked rows are found across the whole household, ignoring member
        privacy, because any remaining reference would block the delete. Other
        records that point at a deleted row are unlinked. Transfer legs reference
        each other, so those links are cleared and flushed before deleting.
        Returns ``(deleted_rows, card_ids)``; does not commit.
        """
        household_id = db_helpers.get_family_id()
        rows = {transaction.id: transaction for transaction in transactions}
        partner_ids = [
            transaction.linked_transaction_id for transaction in rows.values()
            if transaction.linked_transaction_id
        ]
        partners = Transaction.query.filter(
            Transaction.family_id == household_id,
            Transaction.id.in_(partner_ids) | Transaction.linked_transaction_id.in_(list(rows)),
        ).all()
        for partner in partners:
            rows.setdefault(partner.id, partner)

        ids = list(rows)
        payments = CreditCardTransaction.query.filter(
            CreditCardTransaction.family_id == household_id,
            CreditCardTransaction.bank_transaction_id.in_(ids),
        ).all()
        card_ids = {payment.credit_card_id for payment in payments}
        payment_ids = [payment.id for payment in payments]

        from models.plans import PlanItem
        TransactionService._unlink(PlanItem, PlanItem.credit_card_transaction_id, payment_ids)
        TransactionService._unlink(Expense, Expense.credit_card_transaction_id, payment_ids)
        for model, column in TransactionService._bank_transaction_references():
            TransactionService._unlink(model, column, ids)
        for payment in payments:
            db.session.delete(payment)
        for transaction in rows.values():
            transaction.linked_transaction_id = None
        db.session.flush()
        for transaction in rows.values():
            db.session.delete(transaction)
        CreditCardStatementService.refresh_after_changes(card_ids)
        return list(rows.values()), card_ids

    @staticmethod
    def delete_transaction(transaction_id):
        transaction = family_get_or_404(Transaction, transaction_id)
        account_id = transaction.account_id
        account_name = transaction.account.name if transaction.account else 'Unknown'

        deleted, card_ids = TransactionService._delete_with_links([transaction])
        db.session.commit()
        linked_transfer_account_id = next(
            (row.account_id for row in deleted if row.id != transaction.id), None
        )
        linked_card_id = next(iter(card_ids), None)
        return account_id, account_name, linked_card_id, linked_transfer_account_id

    @staticmethod
    def toggle_paid(transaction_id):
        transaction = family_get_or_404(Transaction, transaction_id)
        transaction.is_paid = not transaction.is_paid
        transaction.updated_at = datetime.now()

        if transaction.loan_id:
            loan_payment = family_query(LoanPayment).filter_by(
                bank_transaction_id=transaction.id
            ).first()
            if loan_payment:
                loan_payment.is_paid = transaction.is_paid

        if transaction.credit_card_id:
            card_payment = family_query(CreditCardTransaction).filter_by(
                bank_transaction_id=transaction.id
            ).first()
            if card_payment:
                card_payment.is_paid = transaction.is_paid
                if card_payment.is_paid:
                    card_payment.is_fixed = True
                CreditCardStatementService.refresh_after_changes(
                    [card_payment.credit_card_id], preserve_ids=[card_payment.id],
                )

        if transaction.linked_transaction_id:
            linked_transaction = family_get(Transaction, transaction.linked_transaction_id)
            if linked_transaction:
                linked_transaction.is_paid = transaction.is_paid
                linked_transaction.updated_at = datetime.now()

        expense = family_query(Expense).filter_by(
            bank_transaction_id=transaction.id
        ).first()
        if expense:
            expense.paid_for = transaction.is_paid

        db.session.commit()
        return transaction

    @staticmethod
    def create_transfer(data):
        from_account_id = int(data['from_account_id'])
        to_account_id = int(data['to_account_id'])
        amount = abs(float(data['amount']))
        transfer_date = datetime.strptime(data['transaction_date'], '%Y-%m-%d').date()
        occurrences = int(data.get('occurrences') or 1) if data.get('is_recurring') == 'on' else 1
        if from_account_id == to_account_id:
            raise ValueError('Cannot transfer to the same account')
        if amount <= 0:
            raise ValueError('Amount must be greater than 0')
        if occurrences < 1:
            raise ValueError('Number of occurrences must be at least 1')

        from_account = family_get(Account, from_account_id)
        to_account = family_get(Account, to_account_id)
        if not from_account or not to_account:
            raise ValueError('Invalid account selected')

        from_vendor = family_query(Vendor).filter_by(name=to_account.name).first()
        if not from_vendor:
            from_vendor = Vendor(family_id=db_helpers.get_family_id(), name=to_account.name)
            db.session.add(from_vendor)
            db.session.flush()
        to_vendor = family_query(Vendor).filter_by(name=from_account.name).first()
        if not to_vendor:
            to_vendor = Vendor(family_id=db_helpers.get_family_id(), name=from_account.name)
            db.session.add(to_vendor)
            db.session.flush()

        category = None
        if data.get('category_id'):
            category = family_get(Category, int(data['category_id']))
            if not category:
                raise ValueError('Invalid category selected')
        else:
            category = family_query(Category).filter_by(
                head_budget='Transfer', sub_budget='Account Transfer'
            ).first()
            if not category:
                category = Category(
                    family_id=db_helpers.get_family_id(),
                    name='Account Transfer',
                    head_budget='Transfer',
                    sub_budget='Account Transfer',
                    category_type='Transfer',
                )
                db.session.add(category)
                db.session.flush()

        frequency = data.get('frequency', 'monthly')
        transactions = []
        for occurrence in range(occurrences):
            offsets = {
                'weekly': {'weeks': occurrence},
                'monthly': {'months': occurrence},
                'yearly': {'years': occurrence},
            }
            current_date = transfer_date + relativedelta(**offsets.get(frequency, {}))
            fields = {
                'family_id': db_helpers.get_family_id(),
                'category_id': category.id,
                'item': data.get('description', 'Transfer'),
                'payment_type': 'Transfer',
                'is_paid': data.get('is_paid') == '1',
                'year_month': current_date.strftime('%Y-%m'),
                'week_year': f'{current_date.isocalendar()[1]:02d}-{current_date.year}',
                'day_name': current_date.strftime('%a'),
                'payday_period': PaydayService.get_period_for_date(current_date),
                'transaction_date': current_date,
            }
            outgoing = Transaction(
                **fields, account_id=from_account_id, vendor_id=from_vendor.id,
                amount=-amount, description=f'Transfer to {to_account.name}'
            )
            incoming = Transaction(
                **fields, account_id=to_account_id, vendor_id=to_vendor.id,
                amount=amount, description=f'Transfer from {from_account.name}'
            )
            db.session.add_all([outgoing, incoming])
            db.session.flush()
            outgoing.linked_transaction_id = incoming.id
            incoming.linked_transaction_id = outgoing.id
            transactions.extend([outgoing, incoming])
        db.session.commit()
        return transactions, from_account, to_account

    @staticmethod
    def bulk_edit(transaction_ids, data):
        category_id = TransactionService._int_value(data, 'bulk_category_id')
        vendor_id = TransactionService._int_value(data, 'bulk_vendor_id')
        TransactionService._validate_family_references(
            category_id=category_id, vendor_id=vendor_id
        )
        payment_type = data.get('bulk_payment_type')
        assigned_to = data.get('bulk_assigned_to')
        paid_value = data.get('bulk_is_paid')
        is_paid = True if paid_value == '1' else False if paid_value == '0' else None
        operation = data.get('bulk_amount_operation')
        operation_value = None
        if operation and data.get('bulk_amount_value'):
            operation_value = Decimal(str(data['bulk_amount_value']))
        affected_accounts = set()
        affected_cards = set()
        preserved_payments = set()
        updated = 0

        if operation and operation_value is not None and family_query(Transaction).filter(
            Transaction.id.in_(transaction_ids), Transaction.splits.any(),
        ).first():
            raise ValueError(
                'Some selected transactions are split. Change their amounts from the full edit form '
                'so the split lines stay balanced.'
            )

        for transaction_id in transaction_ids:
            transaction = family_get(Transaction, transaction_id)
            if not transaction:
                continue
            affected_accounts.add(transaction.account_id)
            # A split row's category comes from its lines, so a bulk category leaves it alone.
            if category_id and not transaction.splits:
                transaction.category_id = category_id
            if vendor_id:
                transaction.vendor_id = vendor_id
            if payment_type:
                transaction.payment_type = payment_type
            if assigned_to:
                transaction.assigned_to = assigned_to
            if is_paid is not None:
                transaction.is_paid = is_paid
                if transaction.linked_transaction_id:
                    linked = family_get(Transaction, transaction.linked_transaction_id)
                    if linked:
                        linked.is_paid = is_paid
                        affected_accounts.add(linked.account_id)

            if operation and operation_value is not None:
                current = Decimal(str(transaction.amount))
                if operation == 'set':
                    transaction.amount = operation_value
                elif operation == 'multiply':
                    transaction.amount = current * operation_value / Decimal('100')
                elif operation == 'add':
                    transaction.amount = current + operation_value

                if transaction.linked_transaction_id:
                    linked = family_get(Transaction, transaction.linked_transaction_id)
                    if linked:
                        if operation == 'set':
                            linked.amount = -operation_value
                        elif operation == 'multiply':
                            linked.amount = Decimal(str(linked.amount)) * operation_value / Decimal('100')
                        elif operation == 'add':
                            linked.amount = Decimal(str(linked.amount)) + operation_value
                        affected_accounts.add(linked.account_id)

                if transaction.loan_id:
                    loan_payment = family_query(LoanPayment).filter_by(
                        bank_transaction_id=transaction.id
                    ).first()
                    if loan_payment:
                        if operation == 'set':
                            loan_payment.amount = operation_value
                        elif operation == 'multiply':
                            loan_payment.amount = Decimal(str(loan_payment.amount)) * operation_value / Decimal('100')
                        elif operation == 'add':
                            loan_payment.amount = Decimal(str(loan_payment.amount)) + operation_value
            if transaction.credit_card_id:
                card_payment = family_query(CreditCardTransaction).filter_by(
                    bank_transaction_id=transaction.id,
                ).first()
                if card_payment and not card_payment.is_paid:
                    card_payment.amount = abs(Decimal(str(transaction.amount)))
                    card_payment.is_paid = transaction.is_paid
                    card_payment.is_fixed = True
                    affected_cards.add(card_payment.credit_card_id)
                    preserved_payments.add(card_payment.id)
            transaction.updated_at = datetime.now()
            updated += 1

        CreditCardStatementService.refresh_after_changes(
            affected_cards, preserve_ids=preserved_payments,
        )
        db.session.commit()
        return updated, affected_accounts

    @staticmethod
    def bulk_delete(transaction_ids):
        selected = family_query(Transaction).filter(Transaction.id.in_(transaction_ids)).all()
        if not selected:
            return 0, set(), set()
        deleted, cards_to_recalculate = TransactionService._delete_with_links(selected)
        db.session.commit()
        affected_accounts = {row.account_id for row in deleted}
        return len(selected), affected_accounts, cards_to_recalculate
