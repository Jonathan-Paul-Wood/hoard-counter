from datetime import date
from decimal import Decimal

import pytest

from whc import create_app
from whc.models import db
from whc.ledger import save_record, system_id, void_record
from whc.reports import report_data
from whc.table_totals import table_summary


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr('whc.table_totals.today', lambda: date(2025, 6, 15))
    application = create_app({'TESTING': True, 'COOKIE_SECURE': False,
        'DATABASE_URL': 'sqlite:///:memory:', 'DATA_DIR': str(tmp_path),
        'UPLOAD_DIR': str(tmp_path / 'uploads'), 'BACKUP_DIR': str(tmp_path / 'backups')})
    with application.app_context():
        yield application
        db.session.remove()
        db.drop_all()


def account(name='Cash', typ='Checking', currency='USD'):
    return save_record('account', dict(name=name, type=typ, currency=currency,
        opening_balance='0', opening_date='2025-01-01'), None)


def tx(source, destination, amount, typ='Transfer', **extra):
    return save_record('transaction', dict(source_account_id=source,
        destination_account_id=destination, amount=amount, type=typ,
        date='2025-06-15', description='Matching', **extra), None)


def test_collection_totals_all_pages_filters_and_mutations(app):
    client = app.test_client()
    client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'})
    cash, savings = account(), account('Savings', 'Savings')
    income = tx(system_id('income'), cash.id, '100', 'Income')
    expense = tx(cash.id, system_id('expense'), '20', 'Expense')
    tx(system_id('expense'), cash.id, '5', 'Expense', is_refund=True)
    tx(cash.id, savings.id, '10')
    db.session.commit()

    def get(**params):
        response = client.get('/api/v1/transactions', query_string=params)
        assert response.status_code == 200
        return response.json

    for page in (1, 2, 3, 4):
        data = get(page_size=1, page=page, sort_by='amount')
        assert len(data['items']) == 1
        assert Decimal(data['summary']['amount']) == 85
    assert Decimal(get(account_id=cash.id)['summary']['amount']) == 75
    assert Decimal(get(account_id=savings.id)['summary']['amount']) == 10
    assert Decimal(get(type='Expense')['summary']['amount']) == -15
    assert get(q='no matches')['summary']['amount'] == '0'
    assert get(start='2025-07-01')['summary']['amount'] == '0'
    report = report_data(dict(start='2025-06-15', end='2025-06-15', account_type='Checking'))
    assert Decimal(report['transaction_summary']['amount']) == 75
    save_record('transaction', {'amount': '25'}, None, expense.id, expense.revision)
    void_record('transaction', income.id, None, income.revision)
    db.session.commit()
    assert Decimal(get()['summary']['amount']) == -20


def test_snapshots_reporting_currency_and_cross_currency_transfers(app, monkeypatch):
    save_record('rate', dict(currency='EUR', date='2025-01-01', rate='2'), None)
    cash, euro = account(), account('Euro', currency='EUR')
    transfer = tx(cash.id, euro.id, '100', destination_amount='45').data
    assert Decimal(table_summary([transfer], {'account_id': cash.id})['amount']) == -100
    assert Decimal(table_summary([transfer], {'account_id': euro.id})['amount']) == 90
    assert table_summary([transfer])['amount'] == '0'
    expense = tx(euro.id, system_id('expense'), '10', 'Expense').data
    save_record('rate', dict(currency='EUR', date='2025-06-16', rate='4'), None)
    assert Decimal(table_summary([expense])['amount']) == -20
    monkeypatch.setattr('whc.table_totals.reporting_currency', lambda: 'EUR')
    assert Decimal(table_summary([expense])['amount']) == -10
    monkeypatch.setattr('whc.table_totals.reporting_currency', lambda: 'GBP')
    missing = table_summary([expense])
    assert missing['amount'] is None and missing['incomplete']
    assert 'GBP' in missing['warnings'][0]
    assert table_summary([])['amount'] == '0'


@pytest.mark.parametrize('frequency,interval,amount,expected', [
    ('daily', 1, '12', '-365'), ('weekly', 2, '12', '-26'),
    ('monthly', 3, '12', '-4'), ('yearly', 2, '120', '-5'),
])
def test_subscription_monthly_normalization(app, frequency, interval, amount, expected):
    row = dict(type='Expense', amount=amount, currency='USD', start_date='2025-01-01',
               frequency=frequency, interval=interval)
    assert Decimal(table_summary([row], monthly=True)['amount']) == Decimal(expected)


def test_subscription_dates_signs_rates_precision_and_missing(app):
    base = dict(type='Expense', amount='0.00000001', currency='BTC', start_date='2025-06-15',
                end_date='2025-06-15', frequency='monthly')
    assert table_summary([base], monthly=True)['incomplete']
    save_record('rate', dict(currency='BTC', date='2025-06-15', rate='100000'), None)
    assert Decimal(table_summary([base], monthly=True)['amount']) == Decimal('-0.001')
    assert Decimal(table_summary([{**base, 'type': 'Income'}], monthly=True)['amount']) == Decimal('0.001')
    for override in ({'active': False}, {'start_date': '2025-06-16'}, {'end_date': '2025-06-14'}):
        assert table_summary([{**base, **override}], monthly=True)['amount'] == '0'


def test_subscription_collection_has_monthly_summary_across_pages(app):
    client = app.test_client()
    client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'})
    cash = account()
    for name, amount in [('One', '12'), ('Two', '24')]:
        save_record('subscription', dict(name=name, type='Expense', amount=amount,
            source_account_id=cash.id, destination_account_id=system_id('expense'),
            frequency='yearly', start_date='2025-01-01'), None)
    db.session.commit()
    for page in (1, 2):
        response = client.get('/api/v1/subscriptions', query_string={'page': page, 'page_size': 1})
        assert response.status_code == 200
        assert response.json['summary']['basis'] == 'monthly'
        assert Decimal(response.json['summary']['amount']) == -3
    filtered = client.get('/api/v1/subscriptions?q=One').json
    assert Decimal(filtered['summary']['amount']) == -1


def test_contract_exposes_filtered_summaries():
    from whc.contract import specification
    spec = specification()
    for route, key in [('/transactions', 'summary'), ('/subscriptions', 'summary'),
                       ('/reports/data', 'transaction_summary')]:
        schema = spec['paths'][route]['get']['responses']['200']['content']['application/json']['schema']
        assert schema['properties'][key] == {'$ref': '#/components/schemas/TableSummary'}
        assert key in schema['required']


def test_collection_summary_uses_every_transaction_filter(app):
    client = app.test_client()
    client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'})
    cash = account()
    category = save_record('category', {'name': 'Food'}, None)
    tag = save_record('tag', {'name': 'Shared'}, None)
    subscription = save_record('subscription', dict(name='Groceries', type='Expense',
        amount='10', start_date='2025-06-15', source_account_id=cash.id,
        destination_account_id=system_id('expense')), None)
    tx(cash.id, system_id('expense'), '10', 'Expense', category_id=category.id,
       tag_ids=[tag.id], subscription_id=subscription.id)
    tx(cash.id, system_id('expense'), '20', 'Expense')
    db.session.commit()
    filters = dict(q='Matching', account_id=cash.id, type='Expense', category_id=category.id,
                   tag_id=tag.id, subscription_id=subscription.id, currency='USD',
                   start='2025-06-15', end='2025-06-15')
    response = client.get('/api/v1/transactions', query_string=filters)
    assert response.status_code == 200
    assert Decimal(response.json['summary']['amount']) == -10
    for key, value in dict(q='absent', account_id=system_id('income'), type='Income',
                           category_id=system_id('income'), tag_id=system_id('income'),
                           subscription_id=system_id('income'), currency='EUR',
                           start='2025-06-16', end='2025-06-14').items():
        response = client.get('/api/v1/transactions', query_string={**filters, key: value})
        assert response.status_code == 200
        assert response.json['summary']['amount'] == '0', key
