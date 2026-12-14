from decimal import Decimal, InvalidOperation

from extensions import db
from models.categories import Category
from models.credit_card_transactions import CreditCardTransaction
from models.expenses import Expense
from models.plans import PlanItem
from models.transaction_splits import TransactionSplit
from models.transactions import Transaction
from utils import db_helpers
from utils.db_helpers import family_get, family_query

CENT = Decimal('0.01')
MAX_LINES = 50


class TransactionSplitService:
    """Divide one bank or card transaction into categorised lines.

    The parent keeps its real amount so balances never change; lines only
    re-allocate it across categories, people and plan items.
    """

    @staticmethod
    def _values(data, key):
        if hasattr(data, 'getlist'):
            return data.getlist(key)
        value = data.get(key)
        if value is None:
            return []
        return list(value) if isinstance(value, (list, tuple)) else [value]

    @staticmethod
    def parse_lines(data):
        """Read the repeated ``split_*`` form fields into line dicts.

        Rows left completely blank (no category and no amount) are ignored so
        the editor can keep a spare empty row.
        """
        columns = {
            key: TransactionSplitService._values(data, f'split_{key}')
            for key in ('category_id', 'amount', 'description', 'assigned_to', 'plan_item_id')
        }
        count = max((len(values) for values in columns.values()), default=0)
        lines = []
        for index in range(count):
            row = {
                key: (values[index] if index < len(values) else '') or ''
                for key, values in columns.items()
            }
            row = {key: str(value).strip() for key, value in row.items()}
            if not row['category_id'] and not row['amount']:
                continue
            lines.append(row)
        return lines

    @staticmethod
    def split_block_reason(parent):
        """Return why *parent* can't be split, or ``None`` if it can.

        Rows owned by another feature (transfers, card payments, loans,
        expense claims, income, fuel, statements...) are kept whole so their
        sync code never has to reason about lines.
        """
        if isinstance(parent, CreditCardTransaction):
            if parent.transaction_type != 'Purchase':
                return 'Only card purchases can be split.'
            if parent.bank_transaction_id or parent.linked_cc_transaction_id or parent.statement_id:
                return 'Linked card payments and transfers cannot be split.'
            if parent.id and family_query(Expense).filter_by(
                credit_card_transaction_id=parent.id,
            ).first():
                return 'Card transactions created from expense claims cannot be split.'
            return None

        if parent.linked_transaction_id:
            return 'Transfers between accounts cannot be split.'
        if parent.credit_card_id:
            return 'Credit card payments cannot be split.'
        if parent.loan_id:
            return 'Loan payments cannot be split.'
        if parent.claim_group or parent.reimbursement_group_id or (
            parent.payment_type or ''
        ).startswith('Expense'):
            return 'Expense claim transactions cannot be split.'
        if parent.is_forecasted:
            return 'Forecast transactions cannot be split.'
        if parent.id:
            from services.finance.transaction_service import TransactionService

            for model, column in TransactionService._bank_transaction_references():
                if model is PlanItem:
                    continue
                if model.query.filter(
                    model.family_id == db_helpers.get_family_id(), column == parent.id,
                ).first():
                    return 'This transaction is managed by another part of the app and cannot be split.'
        return None

    @staticmethod
    def _amount(value):
        try:
            amount = Decimal(str(value)).quantize(CENT)
        except (InvalidOperation, ValueError):
            raise ValueError('Enter a valid amount for every split line.')
        if amount <= 0:
            raise ValueError('Each split line needs an amount greater than zero.')
        return amount

    @staticmethod
    def validate_lines(parent_amount, lines):
        """Return cleaned lines, raising ``ValueError`` with a user-facing message."""
        if len(lines) < 2:
            raise ValueError('A split needs at least two lines.')
        if len(lines) > MAX_LINES:
            raise ValueError(f'A split can have at most {MAX_LINES} lines.')
        parent_total = abs(Decimal(str(parent_amount))).quantize(CENT)
        if parent_total == 0:
            raise ValueError('Enter the transaction amount before splitting it.')
        cleaned = []
        for row in lines:
            if not row.get('category_id'):
                raise ValueError('Choose a category for every split line.')
            try:
                category = family_get(Category, int(row['category_id']))
            except (TypeError, ValueError):
                category = None
            if category is None:
                raise ValueError('Invalid category selected for a split line.')
            plan_item = None
            if row.get('plan_item_id'):
                try:
                    plan_item = family_get(PlanItem, int(row['plan_item_id']))
                except (TypeError, ValueError):
                    plan_item = None
                if plan_item is None:
                    raise ValueError('That plan item is not available.')
            assigned_to = (row.get('assigned_to') or '').strip()[:100] or None
            cleaned.append({
                'category': category,
                'amount': TransactionSplitService._amount(row.get('amount')),
                'description': (row.get('description') or '').strip()[:255] or None,
                'assigned_to': assigned_to,
                'plan_item': plan_item,
            })
        plan_ids = [line['plan_item'].id for line in cleaned if line['plan_item']]
        if len(plan_ids) != len(set(plan_ids)):
            raise ValueError('Link each plan item to only one split line.')
        line_total = sum((line['amount'] for line in cleaned), Decimal('0'))
        if line_total != parent_total:
            difference = parent_total - line_total
            raise ValueError(
                f'Split lines total £{line_total:.2f} but the transaction is £{parent_total:.2f} '
                f'(£{abs(difference):.2f} {"left to allocate" if difference > 0 else "over"}).'
            )
        return cleaned

    @staticmethod
    def set_splits(parent, lines):
        """Replace *parent*'s lines with validated *lines*. Does not commit."""
        # The parent may still have no category (the editor disables that field),
        # so nothing may flush until the lines have chosen one.
        with db.session.no_autoflush:
            reason = TransactionSplitService.split_block_reason(parent)
            if reason:
                raise ValueError(reason)
            cleaned = TransactionSplitService.validate_lines(parent.amount, lines)
        sign = Decimal('-1') if Decimal(str(parent.amount)) < 0 else Decimal('1')

        largest = max(cleaned, key=lambda line: line['amount'])['category']
        parent.category_id = largest.id
        if isinstance(parent, CreditCardTransaction):
            parent.head_budget = largest.head_budget
            parent.sub_budget = largest.sub_budget

        TransactionSplitService.clear_splits(parent)
        db.session.flush()
        # The line plan links replace any whole-transaction plan link.
        TransactionSplitService._unlink_parent_plan_items(parent)

        for index, line in enumerate(cleaned):
            split = TransactionSplit(
                family_id=parent.family_id or db_helpers.get_family_id(),
                category_id=line['category'].id,
                amount=line['amount'] * sign,
                description=line['description'],
                assigned_to=line['assigned_to'],
                sort_order=index,
            )
            parent.splits.append(split)
            if line['plan_item'] is not None:
                item = line['plan_item']
                item.transaction = None
                item.credit_card_transaction = None
                item.transaction_split = split

        if parent.recurring_payment_id:
            # Regeneration would overwrite the lines, so a split occurrence is locked.
            parent.is_fixed = True
        return parent.splits

    @staticmethod
    def set_system_splits(parent, lines):
        """Replace the lines of a row owned by another feature (e.g. childcare).

        *lines* are ``(category_id, amount, description, assigned_to)`` tuples with
        positive amounts. Fewer than two lines, or a total that doesn't match the
        parent, leaves the row unsplit. Does not commit.
        """
        TransactionSplitService.clear_splits(parent)
        lines = [line for line in lines if Decimal(str(line[1])) > 0]
        total = sum((Decimal(str(line[1])).quantize(CENT) for line in lines), Decimal('0'))
        if len(lines) < 2 or total != abs(Decimal(str(parent.amount))).quantize(CENT):
            return parent.splits
        sign = Decimal('-1') if Decimal(str(parent.amount)) < 0 else Decimal('1')
        for index, (category_id, amount, description, assigned_to) in enumerate(lines):
            parent.splits.append(TransactionSplit(
                family_id=parent.family_id or db_helpers.get_family_id(),
                category_id=category_id,
                amount=Decimal(str(amount)).quantize(CENT) * sign,
                description=(description or '')[:255] or None,
                assigned_to=(assigned_to or '')[:100] or None,
                sort_order=index,
            ))
        return parent.splits

    @staticmethod
    def _unlink_parent_plan_items(parent):
        if parent.id is None:
            return
        column = (
            PlanItem.credit_card_transaction_id if isinstance(parent, CreditCardTransaction)
            else PlanItem.transaction_id
        )
        for item in family_query(PlanItem).filter(column == parent.id).all():
            item.transaction = None
            item.credit_card_transaction = None

    @staticmethod
    def clear_splits(parent):
        for split in list(parent.splits):
            for item in list(split.plan_items):
                item.transaction_split = None
        parent.splits.clear()

    @staticmethod
    def is_submitted(data):
        return data.get('split_submitted') == '1'

    @staticmethod
    def is_enabled(data):
        return TransactionSplitService.is_submitted(data) and data.get('split_enabled') == '1'

    @staticmethod
    def apply_from_form(parent, data):
        """Apply the split editor's fields to *parent*. Does not commit.

        Forms that don't include the editor (quick edit, bulk edit) leave
        existing lines alone.
        """
        if not TransactionSplitService.is_submitted(data):
            return
        if parent.splits and TransactionSplitService.split_block_reason(parent):
            # Lines on a feature-owned row (e.g. childcare clubs) are kept, unless
            # an edited amount means they no longer add up.
            total = sum((abs(Decimal(str(split.amount))) for split in parent.splits), Decimal('0'))
            if total != abs(Decimal(str(parent.amount))).quantize(CENT):
                TransactionSplitService.clear_splits(parent)
            return
        if TransactionSplitService.is_enabled(data):
            TransactionSplitService.set_splits(parent, TransactionSplitService.parse_lines(data))
        elif parent.splits:
            TransactionSplitService.clear_splits(parent)

    @staticmethod
    def guard_amount_change(parent, old_amount, data):
        """Reject an amount change that would leave split lines out of balance."""
        if not parent.splits or TransactionSplitService.is_submitted(data):
            return
        if Decimal(str(parent.amount)).quantize(CENT) != Decimal(str(old_amount)).quantize(CENT):
            raise ValueError(
                'This transaction is split. Open the full edit form to change its amount '
                'and rebalance the split lines.'
            )

    @staticmethod
    def existing_lines(parent):
        """Rows for the split editor template, including each line's plan item."""
        if parent is None:
            return []
        return [
            {
                'category_id': split.category_id,
                'amount': abs(Decimal(str(split.amount))),
                'description': split.description or '',
                'assigned_to': split.assigned_to or '',
                'plan_item_id': split.plan_items[0].id if split.plan_items else '',
            }
            for split in parent.splits
        ]

    @staticmethod
    def plan_item_options():
        from services.planning.plan_link_service import PlanLinkService

        return PlanLinkService.get_options()[1]
