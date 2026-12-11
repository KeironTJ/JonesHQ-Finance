from tests.auth_helpers import login_client
from decimal import Decimal
from datetime import date
from html.parser import HTMLParser
import pytest
from sqlalchemy import event

from extensions import db
from models.accounts import Account
from models.categories import Category
from models.transactions import Transaction
from models.family import Family
from models.plans import Plan, PlanItem


def _login(client, user_id):
    login_client(client, user_id)


@pytest.mark.parametrize('sort', ['asc', 'desc'])
def test_index_aggregate_has_no_row_ordering_and_counts_all_filtered_rows(app, family, user, monkeypatch, sort):
    account = Account(family_id=family.id, name='Current', account_type='Current')
    category = Category(family_id=family.id, name='General', category_type='expense')
    db.session.add_all([account, category])
    db.session.flush()
    for day, amount, paid in ((1, 100, False), (2, -25, False), (3, 999, True)):
        db.session.add(Transaction(
            family_id=family.id, account_id=account.id, category_id=category.id,
            transaction_date=date(2026, 1, day), amount=amount, is_paid=paid))
    db.session.commit()
    captured = {}

    def render(template, **context):
        captured.update(context)
        return 'rendered'

    monkeypatch.setattr('blueprints.finance.transactions.routes.render_template', render)
    client = app.test_client()
    _login(client, user.id)
    aggregates = []

    def check_aggregate(connection, cursor, statement, parameters, context, executemany):
        if ' AS income' in statement and ' AS expenses' in statement:
            aggregates.append(statement)
            assert 'ORDER BY' not in statement.upper()

    event.listen(db.engine, 'before_cursor_execute', check_aggregate)
    try:
        response = client.get(f'/finance/transactions?is_paid=pending&per_page=1&sort={sort}')
    finally:
        event.remove(db.engine, 'before_cursor_execute', check_aggregate)
    assert response.status_code == 200
    assert len(aggregates) == 1
    assert captured['total_count'] == 2
    assert captured['total_income'] == 100
    assert captured['total_expenses'] == 25
    assert len(captured['transactions']) == 1
    assert captured['transactions'][0].amount == (100 if sort == 'asc' else -25)


@pytest.mark.parametrize('sort', ['asc', 'desc'])
def test_index_running_balances_follow_ledger_order_across_pages(app, family, user, monkeypatch, sort):
    account = Account(family_id=family.id, name='Current', account_type='Current')
    category = Category(family_id=family.id, name='General', category_type='expense')
    db.session.add_all([account, category])
    db.session.flush()
    transactions = [
        Transaction(
            family_id=family.id, account_id=account.id, category_id=category.id,
            transaction_date=date(2026, 1, day), amount=amount, is_paid=paid,
        )
        for day, amount, paid in (
            (3, 5, False), (2, 100, False), (2, -30, True), (2, -25, False), (1, 50, True),
        )
    ]
    db.session.add_all(transactions)
    db.session.commit()
    next_day, credit, _, debit, _ = transactions
    expected = [
        (credit.id, Decimal('150.00')),
        (debit.id, Decimal('95.00')),
        (next_day.id, Decimal('100.00')),
    ]
    if sort == 'desc':
        expected.reverse()

    captured = {}

    def render(template, **context):
        captured.update(context)
        return 'rendered'

    monkeypatch.setattr('blueprints.finance.transactions.routes.render_template', render)
    client = app.test_client()
    _login(client, user.id)

    for page in (1, 2):
        response = client.get('/finance/transactions', query_string={
            'account_id': account.id, 'is_paid': 'pending', 'sort': sort,
            'page': page, 'per_page': 2,
        })

        assert response.status_code == 200
        expected_page = expected[(page - 1) * 2:page * 2]
        assert [txn.id for txn in captured['transactions']] == [txn_id for txn_id, _ in expected_page]
        assert captured['running_balances'] == [balance for _, balance in expected_page]


def test_transaction_index_renders_compact_filters(app, family, user):
    client = app.test_client()
    _login(client, user.id)

    response = client.get('/finance/transactions?search=rent&is_paid=pending')

    assert response.status_code == 200
    assert b'transactionFilterDrawer' in response.data
    assert b'quick-filter-form' in response.data
    assert b'editPaidControl' in response.data
    assert b'Filtered by' in response.data
    assert b'rent' in response.data


@pytest.mark.parametrize('is_paid', [False, True])
def test_transaction_row_actions_omit_lock_control(app, family, user, is_paid):
    account = Account(family_id=family.id, name='Current', account_type='Current')
    category = Category(family_id=family.id, name='General', category_type='expense')
    db.session.add_all([account, category])
    db.session.flush()
    transaction = Transaction(
        family_id=family.id, account_id=account.id, category_id=category.id,
        transaction_date=date.today(), amount=-25, is_paid=is_paid,
    )
    db.session.add(transaction)
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)

    response = client.get('/finance/transactions?payday_period=&is_paid=')

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'aria-label="Transaction actions"' in html
    assert 'title="Link to a plan"' in html
    assert 'title="Lock Transaction"' not in html
    assert 'title="Unlock Transaction"' not in html
    assert ('title="Edit Transaction"' in html) is not is_paid
    assert ('title="Mark as Paid"' in html) is not is_paid
    assert ('title="Delete"' in html) is not is_paid


@pytest.mark.parametrize('script_name', ['', '/mounted'])
@pytest.mark.parametrize('item_value', [None, 'None'])
def test_transaction_modal_actions_use_registered_urls(
    app, family, user, script_name, item_value
):
    account = Account(family_id=family.id, name='Current', account_type='Joint', balance=0, is_active=True)
    category = Category(family_id=family.id, name='General', category_type='expense')
    plan = Plan(family_id=family.id, title='Birthday')
    item = PlanItem(family_id=family.id, plan=plan, title='Books')
    db.session.add_all([account, category, plan, item])
    db.session.flush()
    transaction = Transaction(
        family_id=family.id, account_id=account.id, category_id=category.id,
        transaction_date=date.today(), amount=-25,
        description='Mortgage Payment - Example', item=item_value, is_paid=False,
    )
    db.session.add(transaction)
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)
    environ = {'SCRIPT_NAME': script_name}

    response = client.get('/finance/transactions?payday_period=&is_paid=', environ_overrides=environ)
    assert response.status_code == 200
    html = response.get_data(as_text=True)

    class ModalButtonParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.buttons = {}

        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            if tag == 'button' and attributes.get('data-bs-target') in ('#editTransactionModal', '#linkPlanModal'):
                self.buttons[attributes['data-bs-target']] = attributes

    parser = ModalButtonParser()
    parser.feed(html)
    edit_url = parser.buttons['#editTransactionModal']['data-action-url']
    link_url = parser.buttons['#linkPlanModal']['data-action-url']
    edit_button = parser.buttons['#editTransactionModal']
    assert edit_url == f'{script_name}/finance/transactions/{transaction.id}/edit'
    assert link_url == f'{script_name}/finance/plans/transactions/{transaction.id}/link'
    assert edit_button['data-txn-description'] == 'Mortgage Payment - Example'
    assert edit_button['data-txn-item'] == ''
    assert '<strong>Mortgage Payment - Example</strong>' in html
    assert html.count('form.action = button.dataset.actionUrl;') == 2

    response = client.post(edit_url[len(script_name):], environ_overrides=environ, data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-30', 'transaction_date': date.today().isoformat(),
        'description': edit_button['data-txn-description'],
        'item': edit_button['data-txn-item'], 'is_paid': '1',
    })
    assert response.status_code == 302
    updated = db.session.get(Transaction, transaction.id)
    assert updated.description == 'Mortgage Payment - Example'
    assert updated.item in ('', None)
    assert updated.is_paid is True

    response = client.post(link_url[len(script_name):], environ_overrides=environ, data={
        'plan_item_id': str(item.id),
    })
    assert response.status_code == 302
    assert db.session.get(PlanItem, item.id).transaction_id == transaction.id


def test_consolidated_index_renders_responsive_filters(app, family, user):
    client = app.test_client()
    _login(client, user.id)

    response = client.get('/finance/transactions/consolidated?source=bank&is_paid=pending')

    assert response.status_code == 200
    assert b'consolidatedFilterDrawer' in response.data
    assert b'consolidated-filter-form' in response.data
    assert b'Filtered by' in response.data
    assert b'Bank' in response.data


def test_transaction_create_and_transfer_render_compact_editors(app, family, user):
    client = app.test_client()
    _login(client, user.id)

    create_response = client.get('/finance/transactions/create')
    transfer_response = client.get('/finance/transactions/transfer')

    assert create_response.status_code == 200
    assert b'transaction-editor-page' in create_response.data
    assert b'transactionEditorForm' in create_response.data
    assert transfer_response.status_code == 200
    assert b'transfer-editor-page' in transfer_response.data
    assert b'transferEditorForm' in transfer_response.data


@pytest.mark.parametrize('data', [
    {},
    {'from_account_id': '1', 'to_account_id': '2'},
])
def test_transfer_form_renders_after_missing_required_input(app, family, user, data):
    client = app.test_client()
    _login(client, user.id)

    response = client.post('/finance/transactions/transfer', data=data)

    assert response.status_code == 200
    assert date.today().isoformat().encode() in response.data


def test_create_transaction_route_applies_weekend_choice(app, family, user):
    account = Account(
        family_id=family.id, name='Current', account_type='Joint',
        balance=0, is_active=True,
    )
    category = Category(family_id=family.id, name='Bills', category_type='expense')
    db.session.add_all([account, category])
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)
    response = client.get('/finance/transactions/create')
    assert b'name="weekend_adjustment"' in response.data
    assert b'value="none" selected' in response.data
    html = response.get_data(as_text=True)
    assert html.count('name="weekend_adjustment"') == 1
    series_section = html.index('Create a Transaction Series')
    assert 'Create a finite batch on a schedule.' in html
    assert 'Connect this transaction to a plan item.' in html
    assert 'data-bs-target="#planLinkCollapse"' in html
    assert 'data-bs-target="#transactionSeriesCollapse"' in html
    assert 'aria-controls="planLinkCollapse"' in html
    assert 'aria-controls="transactionSeriesCollapse"' in html
    options_section = html.index('<div id="recurring_options"')
    frequency_field = html.index('for="frequency"', options_section)
    weekend_setting = html.index('name="weekend_adjustment"', options_section)
    recurring_payment_link = html.index(
        'href="/finance/transactions/recurring-payments/create"'
    )
    assert series_section < options_section < frequency_field < weekend_setting
    options_tag = html[options_section:html.index('>', options_section) + 1]
    assert 'display: none' in options_tag
    assert recurring_payment_link >= 0
    assert b'target="_blank" rel="noopener"' in response.data
    response = client.post('/finance/transactions/create', data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-10', 'transaction_date': '2026-12-25',
        'is_recurring': 'on', 'occurrences': '1', 'frequency': 'monthly',
        'weekend_adjustment': 'next',
        'year_month': '2026-12', 'day_name': 'Fri',
    })
    assert response.status_code == 302
    transaction = Transaction.query.one()
    assert transaction.transaction_date == date(2026, 12, 29)
    assert transaction.day_name == 'Tue'


def test_create_single_transaction_does_not_adjust_its_date(app, family, user):
    account = Account(
        family_id=family.id, name='Current', account_type='Joint',
        balance=0, is_active=True,
    )
    category = Category(family_id=family.id, name='Bills', category_type='expense')
    db.session.add_all([account, category])
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)
    response = client.post('/finance/transactions/create', data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-10', 'transaction_date': '2026-12-25',
        'weekend_adjustment': 'next',
    })
    assert response.status_code == 302
    assert Transaction.query.one().transaction_date == date(2026, 12, 25)


def test_transaction_routes_create_edit_delete(app, family, user):
    family_id = family.id
    user_id = user.id
    account = Account(
        family_id=family_id, name='Current', account_type='Joint',
        balance=0, is_active=True
    )
    category = Category(
        family_id=family_id, name='Bills', head_budget='Home',
        sub_budget='Bills', category_type='expense'
    )
    db.session.add_all([account, category])
    db.session.commit()
    account_id = account.id
    category_id = category.id

    client = app.test_client()
    _login(client, user_id)
    response = client.post('/finance/transactions/create', data={
        'account_id': str(account_id),
        'category_id': str(category_id),
        'amount': '-25.50',
        'transaction_date': '2026-01-15',
        'description': 'Created transaction',
        'item': 'Initial item',
        'assigned_to': 'Household',
        'payment_type': 'Direct Debit',
        'is_paid': '1',
    })
    assert response.status_code == 302
    transaction = Transaction.query.one()
    transaction_id = transaction.id
    assert transaction.family_id == family_id
    assert transaction.amount == Decimal('-25.50')

    response = client.get(f'/finance/transactions/{transaction_id}/edit')
    assert response.status_code == 200
    assert b'transaction-editor-page' in response.data
    assert b'transaction-paid-control is-paid' in response.data
    assert b'Included in paid balances' in response.data

    response = client.post(f'/finance/transactions/{transaction_id}/edit', data={
        'account_id': str(account_id),
        'category_id': str(category_id),
        'amount': '-30.00',
        'transaction_date': '2026-02-15',
        'description': 'Updated transaction',
        'item': 'Updated item',
        'assigned_to': 'Household',
        'payment_type': 'Direct Debit',
        'is_paid': '1',
        'txn_fixed': '1',
    })
    assert response.status_code == 302
    transaction = db.session.get(Transaction, transaction_id)
    assert transaction.amount == Decimal('-30.00')
    assert transaction.description == 'Updated transaction'
    assert transaction.year_month == '2026-02'

    response = client.post(f'/finance/transactions/{transaction_id}/delete')
    assert response.status_code == 302
    assert db.session.get(Transaction, transaction_id) is None


def test_transaction_create_and_edit_manage_plan_link(app, family, user):
    account = Account(family_id=family.id, name='Current', account_type='Joint', balance=0, is_active=True)
    category = Category(family_id=family.id, name='Gifts', head_budget='Lifestyle', sub_budget='Gifts', category_type='expense')
    plan = Plan(family_id=family.id, title='Christmas')
    item = PlanItem(family_id=family.id, plan=plan, title='Scooter')
    db.session.add_all([account, category, plan, item])
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)

    response = client.post('/finance/transactions/create', data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-50.00', 'transaction_date': '2026-09-21',
        'description': 'Toy shop', 'plan_item_id': str(item.id),
    })
    transaction = Transaction.query.one()
    assert response.status_code == 302
    assert item.transaction_id == transaction.id

    response = client.post(f'/finance/transactions/{transaction.id}/edit', data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-50.00', 'transaction_date': '2026-09-21',
        'description': 'Toy shop', 'plan_item_id': '',
    })
    assert response.status_code == 302
    assert item.transaction_id is None


def test_transaction_create_can_quick_create_plan_item(app, family, user):
    account = Account(family_id=family.id, name='Current', account_type='Joint', balance=0, is_active=True)
    category = Category(family_id=family.id, name='Gifts', head_budget='Lifestyle', sub_budget='Gifts', category_type='expense')
    plan = Plan(family_id=family.id, title='Birthday')
    db.session.add_all([account, category, plan])
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)

    response = client.post('/finance/transactions/create', data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-35.00', 'transaction_date': '2026-09-21',
        'description': 'Book shop', 'plan_id': str(plan.id),
        'new_plan_item_title': 'Books', 'assigned_to': user.name,
    })
    item = PlanItem.query.one()

    assert response.status_code == 302
    assert item.title == 'Books'
    assert item.assigned_to == user.name
    assert item.transaction_id == Transaction.query.one().id


def test_recurring_transaction_batch_rejects_single_plan_link(app, family, user):
    account = Account(family_id=family.id, name='Current', account_type='Joint', balance=0, is_active=True)
    category = Category(family_id=family.id, name='Gifts', head_budget='Lifestyle', sub_budget='Gifts', category_type='expense')
    plan = Plan(family_id=family.id, title='Christmas')
    item = PlanItem(family_id=family.id, plan=plan, title='RecurringPayment')
    db.session.add_all([account, category, plan, item])
    db.session.commit()
    client = app.test_client()
    _login(client, user.id)

    response = client.post('/finance/transactions/create', data={
        'account_id': str(account.id), 'category_id': str(category.id),
        'amount': '-10.00', 'transaction_date': '2026-09-21',
        'is_recurring': 'on', 'occurrences': '12', 'frequency': 'monthly',
        'plan_item_id': str(item.id),
    })

    assert response.status_code == 302
    assert Transaction.query.count() == 0
    assert item.transaction_id is None


def test_transaction_create_rejects_references_from_another_family(app, family, user):
    account = Account(
        family_id=family.id, name='Current', account_type='Joint',
        balance=0, is_active=True
    )
    other_family = Family(name='Other Family')
    db.session.add_all([account, other_family])
    db.session.flush()
    foreign_category = Category(
        family_id=other_family.id, name='Bills', head_budget='Home',
        sub_budget='Bills', category_type='expense'
    )
    db.session.add(foreign_category)
    db.session.commit()

    client = app.test_client()
    _login(client, user.id)
    response = client.post('/finance/transactions/create', data={
        'account_id': str(account.id),
        'category_id': str(foreign_category.id),
        'amount': '-25.50',
        'transaction_date': '2026-01-15',
    })

    assert response.status_code == 302
    assert Transaction.query.count() == 0


def test_transaction_edit_rejects_references_from_another_family(app, family, user):
    account = Account(
        family_id=family.id, name='Current', account_type='Joint',
        balance=0, is_active=True
    )
    category = Category(
        family_id=family.id, name='Bills', head_budget='Home',
        sub_budget='Bills', category_type='expense'
    )
    other_family = Family(name='Other Family')
    db.session.add_all([account, category, other_family])
    db.session.flush()
    foreign_category = Category(
        family_id=other_family.id, name='Other Bills', head_budget='Other',
        sub_budget='Bills', category_type='expense'
    )
    transaction = Transaction(
        family_id=family.id, account_id=account.id, category_id=category.id,
        amount=-25, transaction_date=date(2026, 1, 15), description='Original'
    )
    db.session.add_all([foreign_category, transaction])
    db.session.commit()

    client = app.test_client()
    _login(client, user.id)
    response = client.post(f'/finance/transactions/{transaction.id}/edit', data={
        'account_id': str(account.id),
        'category_id': str(foreign_category.id),
        'amount': '-30.00',
        'transaction_date': '2026-01-16',
        'description': 'Changed',
    })

    assert response.status_code == 302
    assert transaction.category_id == category.id
    assert transaction.description == 'Original'


def test_transaction_bulk_edit_rejects_references_from_another_family(app, family, user):
    account = Account(
        family_id=family.id, name='Current', account_type='Joint',
        balance=0, is_active=True
    )
    category = Category(
        family_id=family.id, name='Bills', head_budget='Home',
        sub_budget='Bills', category_type='expense'
    )
    other_family = Family(name='Other Family')
    db.session.add_all([account, category, other_family])
    db.session.flush()
    foreign_category = Category(
        family_id=other_family.id, name='Other Bills', head_budget='Other',
        sub_budget='Bills', category_type='expense'
    )
    transaction = Transaction(
        family_id=family.id, account_id=account.id, category_id=category.id,
        amount=-25, transaction_date=date(2026, 1, 15), description='Original'
    )
    db.session.add_all([foreign_category, transaction])
    db.session.commit()

    client = app.test_client()
    _login(client, user.id)
    response = client.post('/finance/transactions/bulk-edit', data={
        'transaction_ids': str(transaction.id),
        'bulk_category_id': str(foreign_category.id),
    })

    assert response.status_code == 302
    assert transaction.category_id == category.id
