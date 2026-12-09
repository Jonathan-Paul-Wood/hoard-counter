from datetime import date
from decimal import Decimal

import pytest

from whc import create_app
from whc.models import db
from whc.ledger import save_record, system_id
from whc.reports import report_data, previous_period, percent_change


@pytest.fixture
def household(tmp_path):
    app = create_app({'TESTING': True, 'DATABASE_URL': 'sqlite:///:memory:',
                      'DATA_DIR': str(tmp_path), 'UPLOAD_DIR': str(tmp_path / 'uploads'),
                      'BACKUP_DIR': str(tmp_path / 'backups')})
    with app.app_context():
        yield
        db.session.remove()
        db.drop_all()


def account(opening='2024-01-01'):
    return save_record('account', {'name': 'Cash', 'type': 'Checking', 'currency': 'USD',
                                  'opening_balance': '1000', 'opening_date': opening}, None)


def expense(cash, amount, when, **extra):
    return save_record('transaction', {'source_account_id': cash.id, 'destination_account_id': system_id('expense'),
        'type': 'Expense', 'amount': amount, 'date': when, 'description': 'Test', **extra}, None)


@pytest.mark.parametrize('start,end,previous_start,previous_end', [
    ('2024-04-01', '2024-06-30', '2024-01-01', '2024-03-31'),
    ('2024-03-01', '2024-03-31', '2024-02-01', '2024-02-29'),
    ('2025-01-01', '2025-12-31', '2024-01-01', '2024-12-31'),
    ('2024-04-03', '2024-05-07', '2024-02-28', '2024-04-02'),
])
def test_equivalent_periods(start, end, previous_start, previous_end):
    assert previous_period(date.fromisoformat(start), date.fromisoformat(end)) == (date.fromisoformat(previous_start), date.fromisoformat(previous_end))


def test_breakdowns_compare_each_group_and_keep_every_nonzero(household):
    cash = account()
    tag = save_record('tag', {'name': 'Holiday'}, None)
    other = save_record('tag', {'name': 'Shared'}, None)
    categories = [save_record('category', {'name': f'Category {i}'}, None) for i in range(12)]
    expense(cash, '20', '2024-03-12', category_id=categories[0].id, tag_ids=[tag.id])
    expense(cash, '40', '2024-04-12', category_id=categories[0].id, tag_ids=[tag.id, other.id])
    for i, category in enumerate(categories[1:], 1):
        expense(cash, str(i), '2024-04-15', category_id=category.id)
    expense(cash, '11', '2024-04-16', category_id=categories[-1].id, is_refund=True)
    report = report_data({'start': '2024-04-01', 'end': '2024-04-30'})
    assert len(report['category_spending']) == 11
    assert [Decimal(r['amount']) for r in report['category_spending']] == [40, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]
    assert Decimal(report['category_spending'][0]['percent_change']) == 100
    tags = {r['tag_id']: r for r in report['tag_spending']}
    assert Decimal(tags[tag.id]['percent_change']) == 100
    assert tags[other.id]['previous'] == '0'
    assert tags[other.id]['percent_change'] is None
    assert len(report['net_worth_trend']) == 1
    assert report['net_worth_trend'][0]['date'] == '2024-04-30'
    assert report['budget_snapshot']['as_of'] == '2024-04-30'
    filtered = report_data({'start': '2024-04-01', 'end': '2024-04-30', 'tag_id': tag.id})
    assert Decimal(filtered['summary']['expenses']) == 40
    assert Decimal(filtered['comparison']['summary']['expenses']['percent_change']) == 100


def test_history_ignores_system_accounts_and_accepts_any_older_financial_account(household):
    account('2024-04-01')
    assert report_data({'start': '2024-04-01', 'end': '2024-04-30'})['comparison'] is None
    account('2024-03-01')
    assert report_data({'start': '2024-04-01', 'end': '2024-04-30'})['comparison'] is not None


def test_weekly_balances_include_final_partial_week(household):
    cash = account()
    expense(cash, '100', '2024-04-07')
    expense(cash, '25', '2024-05-01')
    report = report_data({'start': '2024-04-01', 'end': '2024-05-03'})
    assert [r['date'] for r in report['net_worth_trend']] == ['2024-04-07', '2024-04-14', '2024-04-21', '2024-04-28', '2024-05-03']
    assert Decimal(report['net_worth_trend'][0]['net_worth']) == 900
    assert Decimal(report['net_worth_trend'][-1]['net_worth']) == 875


def test_summary_changes_and_budget_snapshot_use_their_own_date_scopes(household):
    cash = account()
    budget = save_record('budget', {'name': 'Groceries', 'amount': '100', 'period': 'month',
        'frequency': 1, 'start_date': '2024-03-01'}, None)
    for when, amount in [('2024-03-10', '100'), ('2024-04-10', '200')]:
        save_record('transaction', {'source_account_id': system_id('income'), 'destination_account_id': cash.id,
            'type': 'Income', 'amount': amount, 'date': when, 'description': 'Pay'}, None)
    expense(cash, '50', '2024-03-15', budget_id=budget.id)
    expense(cash, '25', '2024-04-15', budget_id=budget.id)
    expense(cash, '10', '2024-05-01', budget_id=budget.id)
    report = report_data({'start': '2024-04-01', 'end': '2024-04-30'})
    changes = report['comparison']['summary']
    assert Decimal(changes['income']['percent_change']) == 100
    assert Decimal(changes['expenses']['percent_change']) == -50
    assert Decimal(changes['net']['percent_change']) == 250
    item = report['budget_snapshot']['items'][0]
    assert Decimal(item['budget']) == 200
    assert Decimal(item['actual']) == 75
    assert Decimal(item['remaining']) == 125


def test_percent_change_handles_zero_and_negative_cash_flow():
    assert percent_change('10', '0') is None
    assert percent_change('0', '0') == '0'
    assert Decimal(percent_change('50', '-100')) == 150
    assert Decimal(percent_change('-150', '-100')) == -50
