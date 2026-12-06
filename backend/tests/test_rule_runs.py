from copy import deepcopy
from uuid import uuid4

import pytest

from test_admin_auth import household
from test_statement_import import configured
from test_pending_imports import jobs, submit, collect, review
from whc.ledger import save_record, system_id, list_records, rule_matches
from whc.models import db


def make_rule(client, headers, name, actions, **extra):
    response = client.post('/api/v1/rules', headers=headers, json=dict(name=name,
        conditions=[dict(field='description', operator='contains', value='Store')], actions=actions, **extra))
    assert response.status_code == 201, response.json
    return response.json['id']


def test_run_selected_rules_with_inclusive_dates_accounts_and_priority(configured):
    app, client, headers, _, _, (account, other, category) = configured
    with app.app_context():
        ids = []
        for own, when in [(account, '2025-02-01'), (account, '2025-02-02'), (other, '2025-02-01'), (account, '2025-01-31')]:
            ids.append(save_record('transaction', dict(type='Expense', source_account_id=own,
                destination_account_id=system_id('expense'), amount='10', date=when, description='Store'), None).id)
        db.session.commit()
    first = make_rule(client, headers, 'First', dict(notes='First'), priority=1)
    last = make_rule(client, headers, 'Last', dict(notes='Last', category_id=category), priority=2)
    make_rule(client, headers, 'Unselected', dict(notes='Unselected'), priority=3)
    disabled = make_rule(client, headers, 'Disabled', dict(notes='Disabled'), priority=4, enabled=False)
    payload = dict(rule_ids=[last, disabled, first], account_ids=[account], start='2025-02-01', end='2025-02-02')
    response = client.post('/api/v1/rules/run', headers=headers, json=payload)
    assert response.status_code == 200, response.json
    assert response.json['total'] == 2
    for index, identity in enumerate(ids):
        row = client.get('/api/v1/transactions/' + identity).json
        assert row.get('notes', '') == ('Last' if index < 2 else '')
        assert row.get('category_id') == (category if index < 2 else None)
    assert client.post('/api/v1/rules/run', headers=headers, json=payload).json['total'] == 0
    assert client.post('/api/v1/rules/run', headers=headers, json={**payload, 'start': '2026-01-01'}).status_code == 400
    assert client.post('/api/v1/rules/run', headers=headers, json={'rule_ids': []}).status_code == 400


def test_manual_create_applies_rules_and_draft_execution_is_not_persisted(jobs):
    (app, client, headers, _, _, (account, _, category)), state = jobs
    with app.app_context():
        tag = save_record('tag', dict(name='Rule tag'), None).id
        db.session.commit()
    make_rule(client, headers, 'Classify', dict(category_id=category, tag_ids=[tag]))
    with app.app_context():
        destination = system_id('expense')
    response = client.post('/api/v1/transactions', headers=headers, json=dict(type='Expense', date='2025-03-01',
        amount='15', description='Store manual', source_account_id=account, destination_account_id=destination))
    assert response.status_code == 201, response.json
    assert response.json['tag_ids'] == [tag]
    identity = submit(client, headers)
    state['ready'] = True
    collect(app, identity)
    original, = review(client)['rows']
    assert original['transaction']['tag_ids'] == [tag]
    make_rule(client, headers, 'Add note', dict(notes='Applied in review'), priority=200)
    edited = deepcopy(original['transaction'])
    edited['description'] = 'Store edited locally'
    response = client.post('/api/v1/rules/apply-drafts', headers=headers, json={'transactions': [edited]})
    assert response.status_code == 200, response.json
    assert response.json['transactions'][0]['description'] == 'Store edited locally'
    assert response.json['transactions'][0]['notes'] == 'Applied in review'
    assert 'applied_rule_ids' not in response.json['transactions'][0]
    assert review(client)['rows'] == [original]


def test_draft_rules_match_subscriptions_and_tolerate_incomplete_drafts(configured):
    app, client, headers, _, _, (account, _, _) = configured
    with app.app_context():
        destination = system_id('expense')
        subscription = save_record('subscription', dict(name='Monthly store', type='Expense',
            source_account_id=account, destination_account_id=destination, currency='USD',
            amount='15', start_date='2025-03-01', frequency='monthly'), None).id
        db.session.commit()
    make_rule(client, headers, 'Note', dict(notes='Reviewed'))
    draft = dict(type='Expense', date='2025-03-02', amount='15', currency='USD',
        description='Store', source_account_id=account, destination_account_id=destination)
    inputs = [draft, {**draft, 'date': ''}, {**draft, 'amount': ''},
              {**draft, 'subscription_id': subscription, 'subscription_date': '2025-02-01'}]
    response = client.post('/api/v1/rules/apply-drafts', headers=headers, json={'transactions': inputs})
    assert response.status_code == 200, response.json
    matched, invalid_date, invalid_amount, explicit = response.json['transactions']
    assert matched['subscription_id'] == subscription
    assert matched['subscription_date'] == '2025-03-01'
    assert invalid_date['date'] == ''
    assert invalid_amount['amount'] == ''
    assert explicit['subscription_date'] == '2025-02-01'
    assert all(row['notes'] == 'Reviewed' for row in response.json['transactions'])
    with app.app_context():
        assert not [record for record in list_records('transaction') if not record.data.get('system')]


def test_draft_subscription_matching_avoids_ambiguous_and_fulfilled_occurrences(configured):
    app, client, headers, _, _, (account, _, _) = configured
    with app.app_context():
        destination = system_id('expense')
        details = dict(type='Expense', source_account_id=account, destination_account_id=destination,
            currency='USD', amount='15', start_date='2025-03-01', frequency='monthly')
        first = save_record('subscription', dict(name='First', **details), None).id
        second = save_record('subscription', dict(name='Second', **details), None).id
        db.session.commit()
    draft = dict(type='Expense', date='2025-03-01', amount='15', currency='USD',
        description='Store', source_account_id=account, destination_account_id=destination)
    def match(value):
        response = client.post('/api/v1/rules/apply-drafts', headers=headers, json={'transactions': [value]})
        assert response.status_code == 200, response.json
        return response.json['transactions'][0]
    assert not match(draft).get('subscription_id')
    make_rule(client, headers, 'Choose first', dict(subscription_id=first))
    assert match(draft)['subscription_id'] == first
    # Manual choices take precedence over a rule's subscription action.
    assert match({**draft, 'subscription_id': second})['subscription_id'] == second
    with app.app_context():
        save_record('transaction', {**draft, 'subscription_id': first}, None)
        db.session.commit()
    assert not match(draft).get('subscription_date')


def test_save_draft_never_approves_selected_rows_then_approve_saves_other_drafts(jobs):
    (app, client, headers, _, _, _), state = jobs
    identity = submit(client, headers)
    state['ready'] = True
    collect(app, identity)
    row, = review(client)['rows']
    row['selected'] = True
    row['transaction']['description'] = 'Draft progress'
    payload = dict(operation_id=str(uuid4()), approve=False, rows=[row])
    response = client.post('/api/v1/transactions/import/review/save', headers=headers, json=payload)
    assert response.status_code == 200, response.json
    assert response.json['total'] == 0
    assert client.post('/api/v1/transactions/import/review/save', headers=headers, json=payload).json == response.json
    with app.app_context():
        assert not [r for r in list_records('transaction') if not r.data.get('system')]
        from whc.models import PendingTransaction
        second = PendingTransaction(submission_id=identity, run_id=str(uuid4()), candidate_id='another',
            uploader_id=db.session.get(PendingTransaction, row['id']).uploader_id, data=deepcopy(row))
        db.session.add(second)
        db.session.commit()
    rows = review(client)['rows']
    rows[0]['selected'] = True
    rows[1]['selected'] = False
    rows[1]['transaction']['description'] = 'Keep this pending edit'
    response = client.post('/api/v1/transactions/import/review/save', headers=headers,
        json=dict(operation_id=str(uuid4()), approve=True, rows=rows))
    assert response.status_code == 200, response.json
    assert response.json['total'] == 1
    remaining, = review(client)['rows']
    assert remaining['transaction']['description'] == 'Keep this pending edit'



@pytest.mark.parametrize('field,actual,expected', [
    ('description', 'Local STORE', 'local store'),
    ('notes', 'Monthly Payment', 'MONTHLY PAYMENT'),
    ('currency', 'USD', 'usd'),
    ('type', 'Expense', 'EXPENSE'),
    ('description', 'Straße', 'STRASSE'),
])
@pytest.mark.parametrize('operator,matched', [('eq', True), ('neq', False), ('contains', True)])
def test_rule_string_comparisons_ignore_case(field, actual, expected, operator, matched):
    rule = dict(conditions=[dict(field=field, operator=operator, value=expected)])
    assert rule_matches(rule, {field: actual}) is matched
    assert rule_matches(rule, {field: 'unrelated'}) is (operator == 'neq')


@pytest.mark.parametrize('operator,expected,matched', [
    ('eq', '10.00', True), ('neq', '10.00', False), ('gte', '9', True), ('lte', '9', False),
])
def test_rule_amount_comparisons_remain_numeric(operator, expected, matched):
    rule = dict(conditions=[dict(field='amount', operator=operator, value=expected)])
    assert rule_matches(rule, dict(amount='10')) is matched


def test_string_comparison_preserves_missing_values_and_tag_membership():
    rule = dict(conditions=[dict(field='notes', operator='eq', value='')])
    assert not rule_matches(rule, {})
    rule['conditions'][0]['value'] = None
    assert rule_matches(rule, {})
    tags = dict(conditions=[dict(field='tag_ids', operator='contains', value='tag-1')])
    assert rule_matches(tags, dict(tag_ids=['tag-1', 'tag-2']))
    assert not rule_matches(tags, dict(tag_ids=['other']))


def test_case_insensitive_equality_applies_to_saved_and_draft_transactions(configured):
    app, client, headers, _, _, (account, _, category) = configured
    response = client.post('/api/v1/rules', headers=headers, json=dict(name='Exact store',
        conditions=[dict(field='description', operator='eq', value='sToRe')],
        actions=dict(category_id=category)))
    assert response.status_code == 201, response.json
    with app.app_context():
        destination = system_id('expense')
    transaction = dict(type='Expense', date='2025-03-01', amount='15', description='STORE',
                       currency='USD', source_account_id=account, destination_account_id=destination)
    saved = client.post('/api/v1/transactions', headers=headers, json=transaction)
    assert saved.status_code == 201, saved.json
    assert saved.json['category_id'] == category
    assert saved.json['description'] == 'STORE'
    draft = client.post('/api/v1/rules/apply-drafts', headers=headers,
                        json=dict(transactions=[{**transaction, 'description': 'store'}]))
    assert draft.status_code == 200, draft.json
    assert draft.json['transactions'][0]['category_id'] == category
    assert draft.json['transactions'][0]['description'] == 'store'
