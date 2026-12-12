import pytest

from test_admin_auth import household
from test_statement_import import configured
from whc.ledger import save_record, system_id
from whc.models import db


def seed(configured):
    app, client, headers, _, _, (account, other, category) = configured
    with app.app_context():
        ids = []
        for i in range(28):
            row = save_record('transaction', dict(type='Expense', source_account_id=account if i < 27 else other,
                destination_account_id=system_id('expense'), date='2025-02-01',
                amount='10', description=f'Store {i}', category_id=category), None)
            ids.append(row.id)
        db.session.commit()
    return client, headers, account, category, ids


def test_bulk_preview_matches_filters_across_pages_and_edits_only_previewed_targets(configured):
    client, headers, account, category, ids = seed(configured)
    filters = dict(account_id=account, q='store', type='Expense', category_id=category,
                   currency='USD', start='2025-02-01', end='2025-02-01')
    listing = client.get('/api/v1/transactions', query_string=filters).json
    preview = client.get('/api/v1/transactions/bulk-edit/preview', query_string={**filters, 'page_size': 1}).json
    assert preview['total'] == listing['total'] == 27
    assert len(preview['targets']) == 27
    assert {t['id'] for t in preview['targets']} == set(ids[:27])
    response = client.post('/api/v1/transactions/bulk-edit', headers=headers,
        json=dict(targets=preview['targets'], field='description', value='Renamed'))
    assert response.status_code == 200, response.json
    assert response.json['total'] == 27
    for i, identity in enumerate(ids):
        tx = client.get('/api/v1/transactions/' + identity).json
        assert tx['description'] == ('Renamed' if i < 27 else 'Store 27')
        assert tx['amount'] == '10'
    assert client.get('/api/v1/transactions/bulk-edit/preview', query_string=filters).json['total'] == 0


def test_stale_preview_rejects_entire_edit_and_amount_recalculates(configured):
    client, headers, account, _, ids = seed(configured)
    targets = client.get('/api/v1/transactions/bulk-edit/preview', query_string={'account_id': account}).json['targets']
    changed = targets[-1]
    assert client.patch('/api/v1/transactions/' + changed['id'], headers=headers,
        json={'revision': changed['revision'], 'notes': 'Changed elsewhere'}).status_code == 200
    response = client.post('/api/v1/transactions/bulk-edit', headers=headers,
        json=dict(targets=targets, field='notes', value='Bulk'))
    assert response.status_code == 409
    assert client.get('/api/v1/transactions/' + targets[0]['id']).json.get('notes', '') != 'Bulk'
    response = client.post('/api/v1/transactions/bulk-edit', headers=headers,
        json=dict(targets=targets[:1], field='amount', value='12.34'))
    assert response.status_code == 200, response.json
    tx = client.get('/api/v1/transactions/' + targets[0]['id']).json
    assert tx['amount'] == tx['destination_amount'] == '12.34'


def test_validation_failure_rolls_back_prior_edits(configured):
    client, headers, account, _, ids = seed(configured)
    with configured[0].app_context():
        # A refund accepts the payee as source; a normal expense does not.
        refund = save_record('transaction', dict(type='Expense', source_account_id=system_id('expense'),
            destination_account_id=account, is_refund=True, amount='5', date='2025-02-01', description='Refund'), None)
        db.session.commit()
        refund_id = refund.id
    targets = [dict(id=ids[0], revision=1), dict(id=refund_id, revision=1)]
    response = client.post('/api/v1/transactions/bulk-edit', headers=headers,
        json=dict(targets=targets, field='source_account_id', value=account))
    assert response.status_code == 400, response.json
    assert client.get('/api/v1/transactions/' + ids[0]).json['revision'] == 1
    assert client.get('/api/v1/transactions/' + refund_id).json['is_refund'] is True


@pytest.mark.parametrize('field,value', [('system', 'opening'), ('is_refund', 'false'), ('tag_ids', 'tag'), ('notes', False)])
def test_invalid_bulk_values_are_rejected(configured, field, value):
    client, headers, _, _, ids = seed(configured)
    response = client.post('/api/v1/transactions/bulk-edit', headers=headers,
        json=dict(targets=[dict(id=ids[0], revision=1)], field=field, value=value))
    assert response.status_code == 400
