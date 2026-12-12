from datetime import date
from decimal import Decimal

import pytest

from test_analytics_exchange import household, expense
from test_exchange_edges import household_factory, commit_archive
from whc.wishlists import savings_plan


def wish(create, **changes):
    return create('wishlists', dict(name='Holiday', amount='1200', start_date='2026-01-01',
        end_date='2026-12-31', frequency=1, period='month') | changes)


def transfer(create, source, destination, wish_id=None, **changes):
    return create('transactions', dict(type='Transfer', source_account_id=source['id'],
        destination_account_id=destination['id'], date='2026-01-01', amount='100',
        description='Savings', wish_id=wish_id) | changes)


def snapshot(client, identity, when='2026-01-31'):
    response = client.get('/api/v1/wishlist-summary', query_string={'as_of': when})
    assert response.status_code == 200, response.json
    return next(w for w in response.json['items'] if w['id'] == identity)


@pytest.mark.parametrize('period,frequency,start,end,count', [
    ('month', 1, '2026-01-01', '2026-12-31', 12),
    ('month', 1, '2026-01-31', '2026-03-30', 2),
    ('month', 1, '2026-01-31', '2026-03-31', 3),
    ('week', 2, '2026-01-01', '2026-01-29', 3),
    ('day', 3, '2026-01-01', '2026-01-07', 3),
    ('year', 1, '2024-02-29', '2028-02-28', 4),
    ('day', 1, '2026-01-01', '2026-01-01', 1),
    ('day', 1, '0001-01-01', '9999-12-31', date.max.toordinal()),
])
def test_plans_count_anchored_deposits_and_round_up(period, frequency, start, end, count):
    plan = savings_plan(dict(amount='100', period=period, frequency=frequency, start_date=start, end_date=end))
    assert plan['planned_deposits'] == count
    assert Decimal(plan['per_period']) * count >= 100
    assert (Decimal(plan['per_period']) - Decimal('.01')) * count < 100


def test_wishes_accrue_only_linked_transfers_and_track_schedule(household):
    _, client, headers, create, account, category = household
    savings = create('accounts', dict(name='Savings', type='Savings', opening_date='2024-01-01'))
    first = wish(create, category_id=category['id'])
    second = wish(create, name='Car', category_id=category['id'])
    assert snapshot(client, first['id'])['saved'] == '0'
    assert snapshot(client, first['id'], '2025-12-31')['status'] == 'upcoming'
    transfer(create, account, savings)  # Matching category/account never creates an implicit allocation.
    create('transactions', expense(account, category, '10', '2026-01-01'))
    added = transfer(create, account, savings, first['id'])
    assert snapshot(client, first['id'])['status'] == 'on_track'
    assert snapshot(client, first['id'])['expected_saved'] == '100.00'
    assert snapshot(client, second['id'])['saved'] == '0'
    removed = transfer(create, savings, account, first['id'], amount='25', wish_direction='remove')
    row = snapshot(client, first['id'])
    assert Decimal(row['saved']) == 75
    assert Decimal(row['progress']) == Decimal('6.25')
    assert row['status'] == 'behind'
    # Future transfers count only after their ledger date.
    transfer(create, account, savings, first['id'], date='2026-12-31', amount='1125')
    assert snapshot(client, first['id'])['saved'] == '75'
    assert snapshot(client, first['id'], '2026-12-31')['status'] == 'funded'
    assert client.delete('/api/v1/transactions/' + removed['id'], headers=headers,
        json={'revision': removed['revision']}).status_code == 200
    assert snapshot(client, first['id'])['saved'] == '100'
    edited = client.patch('/api/v1/transactions/' + added['id'], headers=headers,
        json=dict(revision=added['revision'], wish_id=second['id']))
    assert edited.status_code == 200, edited.json
    assert snapshot(client, first['id'])['saved'] == '0'
    assert snapshot(client, second['id'])['saved'] == '100'
    assert client.get('/api/v1/transactions', query_string={'wish_id': second['id']}).json['total'] == 1


def test_transfer_fx_uses_saved_usd_value_and_plan_does_not_create_postings(household):
    _, client, _, create, account, _ = household
    create('rates', dict(currency='EUR', date='2024-01-01', rate='1.25'))
    euro = create('accounts', dict(name='Euro savings', type='Savings', currency='EUR', opening_date='2024-01-01'))
    item = wish(create)
    transfer(create, euro, account, item['id'], amount='80')
    assert snapshot(client, item['id'])['saved'] == '100.00'
    # Wishes are allocations of existing funds, not credits to the household balance.
    assert Decimal(client.get('/api/v1/accounts/' + account['id']).json['balance']) == 1100
    assert client.get('/api/v1/accounts/' + euro['id']).json['balance'] == '-80'


def test_archive_fulfill_edit_revision_and_protected_references(household):
    _, client, headers, create, account, category = household
    savings = create('accounts', dict(name='Savings', type='Savings', opening_date='2024-01-01'))
    item = wish(create, category_id=category['id'])
    linked = transfer(create, account, savings, item['id'])
    assert client.delete('/api/v1/categories/' + category['id'], headers=headers, json={'revision': category['revision']}).status_code == 409
    assert client.delete('/api/v1/wishlists/' + item['id'], headers=headers, json={'revision': item['revision']}).status_code == 409
    for field, value, status in [('archived', True, 'archived'), ('archived', False, 'on_track'),
                                  ('fulfilled', True, 'fulfilled'), ('fulfilled', False, 'on_track')]:
        result = client.patch('/api/v1/wishlists/' + item['id'], headers=headers,
            json={field: value, 'revision': item['revision']})
        assert result.status_code == 200, result.json
        item = result.json
        row = snapshot(client, item['id'])
        assert row['saved'] == '100'
        assert row['status'] == status
        if value:
            failed = client.post('/api/v1/transactions', headers=headers, json=dict(type='Transfer',
                source_account_id=account['id'], destination_account_id=savings['id'], date='2026-01-01',
                amount='10', description='Closed wish', wish_id=item['id']))
            assert failed.status_code == 409
            assert client.patch('/api/v1/transactions/' + linked['id'], headers=headers,
                json=dict(revision=linked['revision'], notes='Keep the historical link')).status_code == 200
            linked = client.get('/api/v1/transactions/' + linked['id']).json
    updated = client.patch('/api/v1/wishlists/' + item['id'], headers=headers,
        json=dict(revision=item['revision'], name='Holiday fund', amount='2400'))
    assert updated.status_code == 200
    assert snapshot(client, item['id'])['per_period'] == '200.00'
    assert client.patch('/api/v1/wishlists/' + item['id'], headers=headers,
        json=dict(revision=item['revision'], name='Stale update')).status_code == 409


def test_nontransfer_links_and_invalid_directions_are_rejected(household):
    _, client, headers, create, account, category = household
    item = wish(create)
    result = client.post('/api/v1/transactions', headers=headers,
        json=expense(account, category, wish_id=item['id']))
    assert result.status_code == 400
    savings = create('accounts', dict(name='Savings', type='Savings', opening_date='2024-01-01'))
    result = client.post('/api/v1/transactions', headers=headers, json=dict(type='Transfer',
        source_account_id=account['id'], destination_account_id=savings['id'], date='2026-01-01',
        amount='10', description='Invalid direction', wish_id=item['id'], wish_direction='anything'))
    assert result.status_code == 400


@pytest.mark.parametrize('changes', [dict(amount='0'), dict(amount='1.001'), dict(amount='NaN'),
    dict(end_date='2025-01-01'), dict(frequency=0), dict(frequency=True), dict(frequency=1.5),
    dict(period='fortnight'), dict(start_date='not a date')])
def test_schedule_validation_and_estimate_match_creation(household, changes):
    _, client, headers, _, _, _ = household
    data = dict(name='Wish', amount='100', start_date='2026-01-01', end_date='2026-03-01', frequency=1, period='month') | changes
    assert client.post('/api/v1/wishlists/estimate', headers=headers, json=data).status_code == 400
    assert client.post('/api/v1/wishlists', headers=headers, json=data).status_code == 400


def test_estimate_sorting_and_rounding_thresholds(household):
    _, client, headers, create, account, _ = household
    first = wish(create, name='Zebra', amount='100', end_date='2026-03-01')
    second = wish(create, name='Alpha', amount='20', end_date='2026-02-01')
    plan = client.post('/api/v1/wishlists/estimate', headers=headers, json=first)
    assert plan.status_code == 200
    assert plan.json == dict(planned_deposits=3, per_period='33.34')
    assert snapshot(client, first['id'])['expected_saved'] == '33.34'
    for field in ('name', 'amount', 'end_date'):
        rows = client.get('/api/v1/wishlists', query_string={'sort_by': field, 'sort_direction': 'asc'}).json['items']
        assert [r['id'] for r in rows] == [second['id'], first['id']]


def test_archived_fulfilled_wishes_and_transfer_links_roundtrip(household_factory):
    _, source, headers, create = household_factory()
    account = create('accounts', dict(name='Checking', type='Checking', opening_date='2024-01-01'))
    savings = create('accounts', dict(name='Savings', type='Savings', opening_date='2024-01-01'))
    item = wish(create)
    linked = transfer(create, account, savings, item['id'])
    source.patch('/api/v1/wishlists/' + item['id'], headers=headers,
        json=dict(revision=item['revision'], archived=True, fulfilled=True))
    payload = source.get('/api/v1/exports?format=archive').data
    _, target, other_headers, _ = household_factory()
    commit_archive(target, other_headers, payload)
    restored = target.get('/api/v1/wishlists/' + item['id']).json
    assert restored['archived'] is restored['fulfilled'] is True
    assert snapshot(target, item['id'])['saved'] == '100'
    assert target.get('/api/v1/transactions/' + linked['id']).json['wish_id'] == item['id']
