from datetime import date
from decimal import Decimal
from html import unescape

import pytest
from werkzeug.datastructures import MultiDict

from extensions import db
from models.accounts import Account
from models.categories import Category
from models.credit_card_transactions import CreditCardTransaction
from models.credit_cards import CreditCard
from models.family import Family
from models.plans import Plan, PlanItem
from models.transaction_splits import TransactionSplit
from models.transactions import Transaction
from models.users import User
from services.finance.credit_card_service import CreditCardService
from services.finance.transaction_service import TransactionService
from services.finance.transaction_split_service import TransactionSplitService
from tests.auth_helpers import login_client
from utils.db_helpers import family_query


def _card(family):
    return CreditCard(
        family_id=family.id, card_name='Visa', annual_apr=Decimal('20'), monthly_apr=Decimal('1.5'),
        credit_limit=Decimal('1000'), current_balance=Decimal('0'), min_payment_percent=Decimal('2'),
        set_payment=Decimal('50'),
    )


@pytest.fixture
def scoped(monkeypatch, family, user):
    monkeypatch.setattr('utils.db_helpers.get_family_id', lambda: family.id)
    monkeypatch.setattr('utils.db_helpers.get_current_user_id', lambda: user.id)
    return family


@pytest.fixture
def setup(scoped):
    family = scoped
    account = Account(family_id=family.id, name='Current', account_type='Current')
    food = Category(family_id=family.id, name='Food', head_budget='Living', sub_budget='Food', category_type='expense')
    home = Category(family_id=family.id, name='Home', head_budget='Living', sub_budget='Home', category_type='expense')
    db.session.add_all([account, food, home])
    db.session.flush()
    txn = Transaction(
        family_id=family.id, account_id=account.id, category_id=food.id,
        transaction_date=date(2026, 1, 10), amount=Decimal('-100.00'), description='Supermarket',
    )
    db.session.add(txn)
    db.session.commit()
    return {'account': account, 'food': food, 'home': home, 'txn': txn}


def _split_form(lines, **extra):
    data = MultiDict({'split_submitted': '1', 'split_enabled': '1', **extra})
    for category_id, amount, *rest in lines:
        data.add('split_category_id', str(category_id))
        data.add('split_amount', str(amount))
        data.add('split_description', '')
        data.add('split_assigned_to', rest[0] if rest else '')
        data.add('split_plan_item_id', str(rest[1]) if len(rest) > 1 else '')
    return data


def test_set_splits_stores_parent_sign_and_sets_largest_category(setup):
    txn = setup['txn']
    TransactionSplitService.set_splits(txn, TransactionSplitService.parse_lines(
        _split_form([(setup['food'].id, '30'), (setup['home'].id, '70', 'Alex')])
    ))
    db.session.commit()

    assert [split.amount for split in txn.splits] == [Decimal('-30.00'), Decimal('-70.00')]
    assert txn.splits[1].assigned_to == 'Alex'
    assert txn.category_id == setup['home'].id
    assert [(line.category_id, line.amount) for line in txn.category_lines] == [
        (setup['food'].id, Decimal('-30.00')), (setup['home'].id, Decimal('-70.00')),
    ]


@pytest.mark.parametrize('amounts, message', [
    (('30', '60'), '£10.00 left to allocate'),
    (('30', '80'), '£10.00 over'),
    (('100',), 'at least two lines'),
    (('0', '100'), 'greater than zero'),
])
def test_validate_lines_rejects_unbalanced_or_invalid(setup, amounts, message):
    lines = [{'category_id': str(setup['food'].id), 'amount': amount} for amount in amounts]
    with pytest.raises(ValueError, match=message):
        TransactionSplitService.validate_lines(setup['txn'].amount, lines)


def test_split_rejects_other_household_category(setup):
    other = Family(name='Other')
    db.session.add(other)
    db.session.flush()
    foreign = Category(family_id=other.id, name='X', head_budget='X', sub_budget='X', category_type='expense')
    db.session.add(foreign)
    db.session.commit()

    with pytest.raises(ValueError, match='Invalid category'):
        TransactionSplitService.set_splits(setup['txn'], [
            {'category_id': str(foreign.id), 'amount': '50'},
            {'category_id': str(setup['food'].id), 'amount': '50'},
        ])


def test_transfers_and_card_payments_cannot_be_split(setup, scoped):
    card = _card(scoped)
    db.session.add(card)
    db.session.flush()
    payment = Transaction(family_id=scoped.id, account_id=setup['account'].id, credit_card_id=card.id,
                          category_id=setup['food'].id,
                          transaction_date=date(2026, 1, 1), amount=Decimal('-50'))
    card_payment = CreditCardTransaction(family_id=scoped.id, credit_card_id=card.id, date=date(2026, 1, 1),
                                         transaction_type='Payment', item='Payment', amount=Decimal('50'))
    db.session.add_all([payment, card_payment])
    db.session.commit()

    assert 'Credit card payments' in TransactionSplitService.split_block_reason(payment)
    assert 'Only card purchases' in TransactionSplitService.split_block_reason(card_payment)
    with pytest.raises(ValueError):
        TransactionSplitService.set_splits(payment, [
            {'category_id': str(setup['food'].id), 'amount': '25'},
            {'category_id': str(setup['home'].id), 'amount': '25'},
        ])


def test_update_without_editor_keeps_splits_and_blocks_amount_change(setup):
    txn = setup['txn']
    TransactionSplitService.set_splits(txn, [
        {'category_id': str(setup['food'].id), 'amount': '40'},
        {'category_id': str(setup['home'].id), 'amount': '60'},
    ])
    db.session.commit()
    base = {
        'account_id': str(setup['account'].id), 'transaction_date': '2026-01-10',
        'description': 'Supermarket', 'is_paid': '',
    }

    TransactionService.update_transaction(txn.id, {**base, 'amount': '-100.00'})
    assert len(txn.splits) == 2
    assert txn.category_id == setup['home'].id

    with pytest.raises(ValueError, match='This transaction is split'):
        TransactionService.update_transaction(txn.id, {**base, 'amount': '-120.00'})
    db.session.rollback()

    TransactionService.update_transaction(txn.id, MultiDict({
        **base, 'amount': '-100.00', 'category_id': str(setup['food'].id), 'split_submitted': '1',
    }))
    assert txn.splits == []
    assert family_query(TransactionSplit).count() == 0


def test_split_lines_link_plan_items_and_unlink_on_delete(setup, scoped):
    plan = Plan(family_id=scoped.id, title='Birthday', status='active')
    db.session.add(plan)
    db.session.flush()
    item = PlanItem(family_id=scoped.id, plan_id=plan.id, title='Cake', estimated_cost=Decimal('20'),
                    transaction_id=setup['txn'].id)
    db.session.add(item)
    db.session.commit()

    TransactionSplitService.set_splits(setup['txn'], [
        {'category_id': str(setup['food'].id), 'amount': '25', 'plan_item_id': str(item.id)},
        {'category_id': str(setup['home'].id), 'amount': '75'},
    ])
    db.session.commit()

    assert item.transaction_id is None
    assert item.transaction_split_id == setup['txn'].splits[0].id
    assert item.resolved_actual_cost == Decimal('25.00')

    db.session.delete(setup['txn'])
    db.session.commit()
    assert family_query(TransactionSplit).count() == 0
    assert db.session.get(PlanItem, item.id).transaction_split_id is None


def test_split_hidden_when_parent_account_is_private(setup, scoped, monkeypatch):
    other_user = User(email='other@example.com', name='Other', family_id=scoped.id, role='member')
    other_user.set_password('TestPass1!')
    db.session.add(other_user)
    db.session.flush()
    setup['account'].owner_id = other_user.id
    TransactionSplitService.set_splits(setup['txn'], [
        {'category_id': str(setup['food'].id), 'amount': '50'},
        {'category_id': str(setup['home'].id), 'amount': '50'},
    ])
    db.session.commit()

    monkeypatch.setattr('utils.db_helpers.get_current_user_id', lambda: other_user.id)
    assert family_query(TransactionSplit).count() == 2
    monkeypatch.setattr('utils.db_helpers.get_current_user_id', lambda: -1)
    assert family_query(TransactionSplit).count() == 0


def test_bulk_amount_change_rejected_for_split_rows(setup):
    TransactionSplitService.set_splits(setup['txn'], [
        {'category_id': str(setup['food'].id), 'amount': '50'},
        {'category_id': str(setup['home'].id), 'amount': '50'},
    ])
    db.session.commit()
    with pytest.raises(ValueError, match='split'):
        TransactionService.bulk_edit([setup['txn'].id], {'bulk_amount_operation': 'set', 'bulk_amount_value': '10'})


def test_card_purchase_split_and_category_update(app, user, scoped, setup):
    card = _card(scoped)
    db.session.add(card)
    db.session.commit()

    form = _split_form(
        [(setup['food'].id, '12.50'), (setup['home'].id, '7.50')],
        txn_date='2026-01-05', txn_type='Purchase', txn_item='Shop', txn_amount='-20.00',
    )
    form.setlist('split_description', ['Snacks', ''])
    created = CreditCardService.create_transactions(card.id, form)
    purchase = created[0] if isinstance(created, (list, tuple)) else created
    db.session.commit()

    assert [split.amount for split in purchase.splits] == [Decimal('-12.50'), Decimal('-7.50')]
    assert purchase.splits[0].credit_card_transaction_id == purchase.id
    assert (purchase.category_id, purchase.sub_budget) == (setup['food'].id, 'Food')

    client = app.test_client()
    login_client(client, user.id)
    detail = client.get(f'/finance/credit-cards/{card.id}?txn_id={purchase.id}')
    assert detail.status_code == 200
    html = unescape(detail.get_data(as_text=True))
    assert 'Living > Food \u00b7 \u00a312.50' in html
    assert '<span class="text-muted">\u00b7 Snacks</span>' in html


def test_plan_search_lists_split_lines_and_links_one_line(setup, scoped, monkeypatch):
    from services.planning.plan_service import PlanService

    monkeypatch.setattr('services.planning.plan_service.get_family_id', lambda: scoped.id)
    TransactionSplitService.set_splits(setup['txn'], [
        {'category_id': str(setup['food'].id), 'amount': '30', 'description': 'Party food'},
        {'category_id': str(setup['home'].id), 'amount': '70'},
    ])
    plan = Plan(family_id=scoped.id, title='Birthday', status='active')
    db.session.add(plan)
    db.session.commit()
    food_line, home_line = setup['txn'].splits

    results = PlanService.search_transactions('party', plan.plan_type)
    assert [result['id'] for result in results] == [f'split:{food_line.id}', f'split:{home_line.id}']
    assert 'Party food' in results[0]['label']
    assert [result['id'] for result in PlanService.search_transactions('70', plan.plan_type)] == [
        f'split:{food_line.id}', f'split:{home_line.id}',
    ]

    first = PlanService.add_item(plan, {'title': 'Cake', 'transaction_ref': f'split:{food_line.id}'})
    second = PlanService.add_item(plan, {'title': 'Snacks', 'transaction_ref': f'split:{food_line.id}'})
    assert first.transaction_split_id is None
    assert second.resolved_actual_cost == Decimal('30.00')
    assert PlanService.search_transactions('party', plan.plan_type)[0]['linked_to'] == 'Birthday: Snacks'

    with pytest.raises(ValueError, match='split'):
        PlanService.add_item(plan, {'title': 'Whole', 'transaction_ref': f'bank:{setup["txn"].id}'})


def test_bank_form_renders_split_editor_and_saves_lines(app, user, setup):
    client = app.test_client()
    login_client(client, user.id)
    txn = setup['txn']

    listing = client.get(f'/finance/transactions?category_id={setup["food"].id}')
    assert f'/finance/transactions/{txn.id}/edit'.encode() in listing.data
    assert b'#splitEditor' in listing.data
    assert b'id="editTransactionFullLink"' in listing.data
    assert b'id="quickSplitEditor"' in listing.data

    page = client.get(f'/finance/transactions/{txn.id}/edit')
    assert page.status_code == 200
    assert b'id="splitEditor"' in page.data
    assert b'js/split_editor.js' in page.data

    response = client.post(f'/finance/transactions/{txn.id}/edit', data=_split_form(
        [(setup['food'].id, '45.00'), (setup['home'].id, '55.00')],
        account_id=str(setup['account'].id), transaction_date='2026-01-10',
        amount='-100.00', description='Supermarket',
    ))
    assert response.status_code == 302
    db.session.expire_all()
    assert [split.amount for split in db.session.get(Transaction, txn.id).splits] == [
        Decimal('-45.00'), Decimal('-55.00'),
    ]

    listing = client.get(f'/finance/transactions?category_id={setup["home"].id}')
    assert b'Split (2)' in listing.data
    html = unescape(listing.get_data(as_text=True))
    assert 'Food \u00b7 \u00a345.00' in html
    assert 'Home \u00b7 \u00a355.00' in html
