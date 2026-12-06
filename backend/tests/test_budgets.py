from datetime import date
from decimal import Decimal

import pytest
from alembic import command
import sqlalchemy as sa

from test_analytics_exchange import household, expense
from whc.budgets import credit_count
from whc.ledger import system_id
from whc.migrations import migration_config


@pytest.mark.parametrize('period,frequency,start,end,count', [
    ('day', 1, '2026-01-01', '2026-01-03', 3),
    ('week', 1, '2026-01-01', '2026-01-15', 3),
    ('week', 2, '2026-01-01', '2026-01-28', 2),
    ('day', 3, '2026-01-01', '2026-01-07', 3),
    ('year', 2, '2024-02-29', '2028-02-28', 2),
    ('month', 1, '2026-01-31', '2026-03-30', 2),
    ('month', 1, '2026-01-31', '2026-03-31', 3),
    ('month', 3, '2026-01-31', '2026-07-31', 3),
    ('year', 1, '2024-02-29', '2028-02-28', 4),
    ('year', 1, '2024-02-29', '2028-02-29', 5),
    ('day', 1, '2026-01-01', '2025-12-31', 0),
])
def test_anchored_credit_counts(period, frequency, start, end, count):
    data = dict(period=period, frequency=frequency, start_date=start)
    assert credit_count(data, date.fromisoformat(end)) == count
    data['end_date'] = start
    assert credit_count(data, date.fromisoformat(end)) == (end >= start)


def test_indefinite_daily_schedule_does_not_expand_history():
    assert credit_count(dict(period='day', frequency=1, start_date='0001-01-01'), date.max) == date.max.toordinal()


def test_upgrade_resets_budget_data(tmp_path):
    engine = sa.create_engine('sqlite:///' + (tmp_path / 'migration.db').as_posix())
    config = migration_config()
    config.attributes['engine'] = engine
    command.upgrade(config, '0003_recurring_budgets')
    metadata = sa.MetaData()
    records = sa.Table('records', metadata, autoload_with=engine)
    audit = sa.Table('audit_events', metadata, autoload_with=engine)
    with engine.begin() as connection:
        for identity, kind, deleted in [('budget', 'budget', False), ('deleted-budget', 'budget', True), ('category', 'category', False)]:
            connection.execute(records.insert().values(id=identity, kind=kind, data=dict(name=identity), revision=7, last_modified='original', deleted=deleted))
            connection.execute(audit.insert().values(id=identity, record_id=identity, kind=kind, action='create', origin='manual', after=dict(name=identity), created_at='original'))
    command.upgrade(config, 'head')
    command.upgrade(config, 'head')
    with engine.connect() as connection:
        assert connection.execute(sa.select(records.c.id).where(records.c.kind == 'budget')).all() == []
        assert connection.execute(sa.select(audit.c.id)).scalars().all() == ['category']
        assert connection.execute(sa.select(records.c.revision).where(records.c.id == 'category')).scalar_one() == 7
        assert connection.execute(sa.select(sa.func.count()).select_from(records).where(records.c.kind == 'account')).scalar_one() == 6



def budget(create, category=None, **extra):
    return create('budgets', dict(amount='100', start_date='2026-01-01',
                                 period='month', frequency=1,
                                 category_id=category['id'] if category else None, **extra))


def snapshot(client, identity, when='2026-02-28'):
    data = client.get('/api/v1/budget-summary?as_of=' + when).json
    return next(row for row in data['items'] if row['budget_id'] == identity)


def test_independent_allowances_only_use_explicit_links(household):
    _, client, headers, create, account, category = household
    first = budget(create, category, name='Food')
    second = budget(create, category, name='Treats')
    unclassified = budget(create, name='Other')
    create('transactions', expense(account, category, '70', '2026-01-10'))
    linked = create('transactions', expense(account, category, '30', '2026-01-10', budget_id=first['id']))
    create('transactions', expense(account, category, '10', '2026-01-10', budget_id=second['id']))
    assert Decimal(snapshot(client, first['id'])['remaining']) == 170
    assert Decimal(snapshot(client, second['id'])['remaining']) == 190
    assert Decimal(snapshot(client, unclassified['id'])['remaining']) == 200
    changed = client.patch('/api/v1/transactions/' + linked['id'], headers=headers,
                           json=dict(revision=linked['revision'], budget_id=second['id']))
    assert changed.status_code == 200
    assert Decimal(snapshot(client, first['id'])['remaining']) == 200
    assert Decimal(snapshot(client, second['id'])['remaining']) == 160
    assert client.patch('/api/v1/transactions/' + linked['id'], headers=headers,
                        json=dict(revision=changed.json['revision'], budget_id=None)).status_code == 200
    assert Decimal(snapshot(client, second['id'])['remaining']) == 190
    assert client.get('/api/v1/transactions?budget_id=' + second['id']).json['total'] == 1


def test_ended_contributions_remain_enabled_until_allowance_spent(household):
    _, client, headers, create, account, category = household
    item = budget(create, end_date='2026-01-01')
    assert snapshot(client, item['id'])['enabled']
    payment = create('transactions', expense(account, category, '100', '2026-02-01', budget_id=item['id']))
    assert snapshot(client, item['id'])['closed']
    result = client.post('/api/v1/transactions', headers=headers,
                         json=expense(account, category, '1', '2026-02-02', budget_id=item['id']))
    assert result.status_code == 409
    # Existing links can still be edited, unlinked, or voided after closing.
    changed = client.patch('/api/v1/transactions/' + payment['id'], headers=headers,
                           json=dict(revision=payment['revision'], description='Updated'))
    assert changed.status_code == 200
    assert client.delete('/api/v1/transactions/' + payment['id'], headers=headers,
                         json=dict(revision=changed.json['revision'])).status_code == 200
    assert snapshot(client, item['id'])['enabled']


def test_contributing_budget_can_be_overdrawn_and_refunds_restore_allowance(household):
    _, client, _, create, account, category = household
    item = budget(create)
    create('transactions', expense(account, category, '250', '2026-01-10', budget_id=item['id']))
    state = snapshot(client, item['id'], '2026-01-31')
    assert state['enabled'] and state['contributing']
    assert Decimal(state['remaining']) == -150
    create('transactions', dict(source_account_id=system_id('expense'), destination_account_id=account['id'],
           type='Expense', date='2026-01-11', amount='25', description='Refund', is_refund=True, budget_id=item['id']))
    assert Decimal(snapshot(client, item['id'], '2026-01-31')['actual']) == 225


def test_manual_closing_stops_credits_preserves_allowance_and_links(household):
    _, client, headers, create, account, category = household
    item = budget(create)
    payment = create('transactions', expense(account, category, '20', '2026-01-10', budget_id=item['id']))
    closed = client.patch('/api/v1/budgets/' + item['id'], headers=headers,
                          json=dict(revision=item['revision'], closed_on='2026-01-31'))
    assert closed.status_code == 200
    state = snapshot(client, item['id'], '2026-03-01')
    assert state['closed'] and not state['enabled']
    assert Decimal(state['remaining']) == 80
    assert client.post('/api/v1/transactions', headers=headers,
                       json=expense(account, category, '1', '2026-02-01', budget_id=item['id'])).status_code == 409
    assert client.delete('/api/v1/budgets/' + item['id'], headers=headers,
                         json=dict(revision=closed.json['revision'])).status_code == 409
    reopened = client.patch('/api/v1/budgets/' + item['id'], headers=headers,
                            json=dict(revision=closed.json['revision'], closed_on=None))
    assert reopened.status_code == 200
    assert snapshot(client, item['id'], '2026-03-01')['enabled']


def test_monthly_progress_and_reports_use_budget_links(household):
    _, client, _, create, account, category = household
    item = create('budgets', dict(amount='5', period='day', frequency=1, start_date='2026-08-01'))
    create('transactions', expense(account, category, '40', '2026-08-31', budget_id=item['id']))
    create('transactions', expense(account, category, '30', '2026-09-02', budget_id=item['id']))
    create('transactions', expense(account, category, '999', '2026-09-03'))
    state = snapshot(client, item['id'], '2026-09-10')
    assert Decimal(state['monthly_budget']) == 150
    assert Decimal(state['monthly_actual']) == 30
    assert Decimal(state['budget']) == 205
    data = client.get('/api/v1/reports/data?start=2026-09-01&end=2026-09-10').json
    assert Decimal(data['budgets'][0]['total_actual']) == 70


def test_projections_keep_budgets_separate_and_ignore_unlinked_subscriptions(household, monkeypatch):
    _, client, headers, create, account, category = household
    monkeypatch.setattr('whc.analytics.today', lambda: date(2026, 1, 15))
    first = budget(create, category)
    second = budget(create, category)
    sub = create('subscriptions', dict(name='Delivery', source_account_id=account['id'],
        destination_account_id=system_id('expense'), amount='10', type='Expense', currency='USD',
        start_date='2026-01-20', frequency='monthly', category_id=category['id']))
    create('transactions', expense(account, category, '20', '2026-01-10', budget_id=first['id']))
    create('transactions', expense(account, category, '12', '2026-02-20', budget_id=first['id'],
                                   subscription_id=sub['id'], subscription_date='2026-02-20'))
    data = client.post('/api/v1/budget-projections', headers=headers,
                       json=dict(date='2026-03-31', budget_ids=[first['id'], second['id'], second['id']])).json
    assert len(data['items']) == 2
    assert Decimal(data['items'][0]['subscription_expenses']) == 0
    results = {row['budget_id']: row for row in data['items']}
    assert Decimal(results[first['id']]['projected_allowance']) == 268
    assert Decimal(results[second['id']]['projected_allowance']) == 300
    single = client.get('/api/v1/budgets/' + first['id'] + '/projection?date=2026-03-31').json
    assert single == results[first['id']]


def test_budget_validation_and_upcoming_status(household):
    _, client, headers, create, account, category = household
    payload = dict(amount='10', start_date='2026-01-01', period='week', frequency=2)
    for change in (dict(amount='-1'), dict(period='yearly'), dict(frequency=0), dict(frequency=True),
                   dict(frequency=1.5), dict(start_date='bad'), dict(end_date='2025-12-31'),
                   dict(closed_on='bad'), dict(closed_on='2025-12-31')):
        assert client.post('/api/v1/budgets', headers=headers, json={**payload, **change}).status_code == 400
    item = budget(create)
    assert snapshot(client, item['id'], '2025-12-31')['status'] == 'upcoming'
    assert client.post('/api/v1/transactions', headers=headers,
                       json=expense(account, category, '1', '2025-12-31', budget_id=item['id'])).status_code == 409
    assert client.get('/api/v1/budget-summary?as_of=bad').status_code == 400



def test_linked_amounts_use_saved_usd_conversion_and_ignore_transfers(household):
    _, client, headers, create, account, category = household
    item = budget(create)
    foreign = create('accounts', dict(name='Euro', type='Checking', currency='EUR', opening_date='2025-01-01'))
    create('rates', dict(currency='EUR', date='2026-01-01', rate='1.25'))
    create('transactions', expense(foreign, category, '20', '2026-01-02', budget_id=item['id']))
    assert Decimal(snapshot(client, item['id'], '2026-01-31')['remaining']) == 75
    transfer = dict(type='Transfer', date='2026-01-03', source_account_id=account['id'],
                    destination_account_id=foreign['id'], amount='10', destination_amount='8',
                    description='Move cash', budget_id=item['id'])
    assert client.post('/api/v1/transactions', headers=headers, json=transfer).status_code == 400


def test_moving_a_linked_transaction_respects_budget_dates(household):
    _, client, headers, create, account, category = household
    item = budget(create, end_date='2026-01-01')
    payment = create('transactions', expense(account, category, '100', '2026-02-01', budget_id=item['id']))
    changed = client.patch('/api/v1/transactions/' + payment['id'], headers=headers,
                           json=dict(revision=payment['revision'], date='2026-02-02'))
    assert changed.status_code == 200
    assert client.patch('/api/v1/transactions/' + payment['id'], headers=headers,
                        json=dict(revision=changed.json['revision'], date='2025-12-31')).status_code == 409



def test_archive_restores_links_even_after_budget_was_closed_retroactively(household, tmp_path):
    import io
    from whc import create_app
    _, client, headers, create, account, category = household
    item = budget(create)
    payment = create('transactions', expense(account, category, '20', '2026-01-10', budget_id=item['id']))
    assert client.patch('/api/v1/budgets/' + item['id'], headers=headers,
                        json=dict(revision=item['revision'], closed_on='2026-01-05')).status_code == 200
    archive = client.get('/api/v1/exports?format=archive')
    folder = tmp_path / 'restored'
    app = create_app(dict(TESTING=True, COOKIE_SECURE=False, DATA_DIR=str(folder),
                          UPLOAD_DIR=str(folder / 'uploads'), BACKUP_DIR=str(folder / 'backups'),
                          DATABASE_URL='sqlite:///' + str(folder / 'test.db')))
    other = app.test_client()
    other.post('/api/v1/auth/setup', json=dict(username='owner2', password='another correct long password'))
    auth = {'X-CSRF-Token': other.get('/api/v1/auth/session').json['csrf_token']}
    preview = other.post('/api/v1/imports/preview', headers=auth,
                         data={'kind': 'archive', 'file': (io.BytesIO(archive.data), 'archive.zip')})
    assert preview.status_code == 200 and not preview.json['errors'], preview.json
    committed = other.post('/api/v1/imports/commit', headers=auth, json=dict(token=preview.json['token']))
    assert committed.status_code == 200, committed.json
    assert other.get('/api/v1/transactions/' + payment['id']).json['budget_id'] == item['id']
    restored = snapshot(other, item['id'])
    assert restored['closed'] and Decimal(restored['remaining']) == 80
