from copy import deepcopy
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from test_admin_auth import household
from test_statement_import import configured
from test_pending_imports import jobs, submit, collect, review
from whc.ledger import save_record, list_records
from whc.models import db, PendingTransaction


def test_approval_reports_all_invalid_rows_and_preserves_pending_rows(jobs):
    (app, client, headers, _, _, _), state = jobs
    identity = submit(client, headers)
    state['ready'] = True
    collect(app, identity)
    row, = review(client)['rows']
    with app.app_context():
        original = db.session.get(PendingTransaction, row['id'])
        db.session.add(PendingTransaction(submission_id=identity, run_id=str(uuid4()), candidate_id='second',
            uploader_id=original.uploader_id, data=deepcopy(original.data)))
        db.session.commit()
    rows = review(client)['rows']
    rows[0]['transaction']['amount'] = 'invalid'
    rows[1]['transaction']['date'] = 'invalid'
    for row in rows:
        row['selected'] = True
    response = client.post('/api/v1/transactions/import/review/save', headers=headers,
        json=dict(operation_id=str(uuid4()), approve=True, rows=rows))
    assert response.status_code == 400, response.json
    failures = response.json['error']['details']['rows']
    assert {failure['row_id'] for failure in failures} == {row['id'] for row in rows}
    assert all(failure['errors'] for failure in failures)
    assert len(review(client)['rows']) == 2
    with app.app_context():
        assert not [record for record in list_records('transaction') if not record.data.get('system')]
    # A retry only reports the row that remains invalid.
    rows[0]['transaction']['amount'] = '12.50'
    response = client.post('/api/v1/transactions/import/review/save', headers=headers,
        json=dict(operation_id=str(uuid4()), approve=True, rows=rows))
    assert [failure['row_id'] for failure in response.json['error']['details']['rows']] == [rows[1]['id']]
    for row in rows:
        row['revision'] += 1
    response = client.post('/api/v1/transactions/import/review/save', headers=headers,
        json=dict(operation_id=str(uuid4()), approve=True, rows=rows))
    assert response.status_code == 409, response.json
    assert {failure['row_id'] for failure in response.json['error']['details']['rows']} == {row['id'] for row in rows}


def test_valuation_search_account_dates_and_pagination(configured):
    app, client, headers, _, _, (account, other, _) = configured
    with app.app_context():
        for own, when, amount in [(account, '2025-01-01', '100'), (account, '2025-02-01', '200'),
                                  (account, '2025-03-01', '300'), (other, '2025-02-01', '400')]:
            save_record('valuation', dict(account_id=own, date=when, amount=amount), None)
        db.session.commit()
    base = '/api/v1/valuations?'
    assert client.get(base + 'q=checking').json['total'] == 3
    assert client.get(base + 'q=400').json['total'] == 1
    assert client.get(base + 'q=2025-02-01').json['total'] == 2
    result = client.get(base + f'q=checking&account_id={account}&start=2025-02-01&end=2025-03-01&page_size=1&page=2&sort_by=date&sort_direction=asc')
    assert result.status_code == 200, result.json
    assert result.json['total'] == 2
    assert [row['date'] for row in result.json['items']] == ['2025-03-01']
    assert client.get(base + f'q=checking&account_id={other}').json['total'] == 0


@pytest.mark.parametrize('kind', ['Checking', 'Savings', 'Credit Card'])
def test_projection_excludes_non_investments_and_rejects_their_assumptions_and_flows(configured, monkeypatch, kind):
    app, client, headers, _, _, _ = configured
    monkeypatch.setattr('whc.analytics.today', lambda: date(2026, 1, 1))
    with app.app_context():
        portfolio = save_record('account', dict(name='Invested', type='Brokerage', opening_balance='100', opening_date='2025-01-01'), None).id
        other = save_record('account', dict(name='Not invested', type=kind, opening_balance='50', opening_date='2025-01-01'), None).id
        db.session.commit()
    response = client.post('/api/v1/projections', headers=headers, json=dict(date='2027-01-01'))
    assert response.status_code == 200, response.json
    assert [row['account_id'] for row in response.json['accounts']] == [portfolio]
    assert Decimal(response.json['total']) == 100
    for extra in [dict(assumptions=[dict(account_id=other, annual_rate='0.1')]),
                  dict(flows=[dict(account_id=other, date='2026-02-01', amount='1')])]:
        response = client.post('/api/v1/projections', headers=headers, json=dict(date='2027-01-01', **extra))
        assert response.status_code == 400, response.json
        assert 'investment type' in response.json['error']['message']
