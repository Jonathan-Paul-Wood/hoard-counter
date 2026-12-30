from datetime import date
from decimal import Decimal
import pytest

from whc import create_app
from whc.models import db, Posting, AuditEvent
from whc.ledger import (save_record, get_record, list_records, account_balance,
                        system_id, public_record, void_record, balance_history)
from whc.recurrence import occurrences
from whc.validation import ApiError, INVESTMENT_TYPES


@pytest.fixture
def app(tmp_path):
    application = create_app({"TESTING": True, "DATABASE_URL": "sqlite:///:memory:",
                              "DATA_DIR": str(tmp_path), "UPLOAD_DIR": str(tmp_path / "uploads"),
                              "BACKUP_DIR": str(tmp_path / "backups"), "COOKIE_SECURE": False})
    with application.app_context():
        yield application
        db.session.remove()
        db.drop_all()


def account(name="Checking", opening="100", currency="USD", typ="Checking"):
    return save_record("account", {"name": name, "type": typ, "currency": currency,
                                  "opening_balance": opening, "opening_date": "2025-01-01"}, None)


def transaction(source, destination, amount="10", when="2025-01-05", typ="Transfer", **extra):
    return save_record("transaction", {"source_account_id": source, "destination_account_id": destination,
                                       "amount": amount, "date": when, "type": typ,
                                       "description": "Example transaction", **extra}, None)


def assert_balanced():
    for record in list_records("transaction"):
        postings = db.session.scalars(db.select(Posting).where(Posting.transaction_id == record.id)).all()
        assert len(postings) >= 2
        assert sum((Decimal(p.usd_amount) for p in postings), Decimal(0)) == 0


def test_table_sorting_before_pagination_and_by_displayed_names(app):
    client = app.test_client()
    assert client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'}).status_code == 201
    alpha = account('Alpha')
    zulu = account('Zulu')
    food = save_record('category', {'name': 'Food'}, None)
    income = transaction(system_id('income'), zulu.id, '2', typ='Income')
    expense = transaction(alpha.id, system_id('expense'), '10', typ='Expense', category_id=food.id)
    transfer = transaction(zulu.id, alpha.id, '100', when='2025-01-06')
    db.session.commit()

    def ids(resource, **params):
        response = client.get('/api/v1/' + resource, query_string=params)
        assert response.status_code == 200
        return [r['id'] for r in response.json['items']]

    assert ids('transactions', sort_by='amount', page_size=1, page=1) == [expense.id]
    assert ids('transactions', sort_by='amount', page_size=1, page=2) == [income.id]
    assert ids('transactions', sort_by='amount', sort_direction='desc') == [transfer.id, income.id, expense.id]
    assert ids('transactions', sort_by='account', page_size=1) == [expense.id]
    assert ids('transactions', sort_by='category', page_size=1) == [expense.id]
    assert ids('transactions', sort_by='date', sort_direction='desc', page_size=1) == [transfer.id]
    assert ids('transactions', sort_by='amount', type='Income') == [income.id]

    first = save_record('valuation', {'account_id': zulu.id, 'date': '2025-01-01', 'amount': '2'}, None)
    second = save_record('valuation', {'account_id': alpha.id, 'date': '2025-01-02', 'amount': '10'}, None)
    db.session.commit()
    assert ids('valuations', sort_by='account_id') == [second.id, first.id]
    assert ids('valuations', sort_by='amount') == [first.id, second.id]
    assert ids('valuations', sort_by='date', sort_direction='desc') == [second.id, first.id]
    for params in ({'sort_by': 'invalid'}, {'sort_by': 'date', 'sort_direction': 'invalid'}):
        assert client.get('/api/v1/transactions', query_string=params).status_code == 400


def test_subscription_sorting_all_columns_and_pagination(app):
    client = app.test_client()
    assert client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'}).status_code == 201
    checking = account()
    first = save_record('subscription', {
        'name': 'alpha', 'amount': '2', 'type': 'Expense',
        'source_account_id': checking.id, 'destination_account_id': system_id('expense'),
        'frequency': 'monthly', 'interval': 2, 'start_date': '2025-01-01',
    }, None)
    second = save_record('subscription', {
        'name': 'Zulu', 'amount': '10', 'type': 'Income',
        'source_account_id': system_id('income'), 'destination_account_id': checking.id,
        'frequency': 'monthly', 'interval': 10, 'start_date': '2025-02-01', 'end_date': '2025-12-01',
    }, None)
    db.session.commit()

    for field in ('name', 'amount', 'frequency', 'start_date', 'end_date', 'type'):
        for direction, expected in (('asc', [first.id, second.id]), ('desc', [second.id, first.id])):
            response = client.get('/api/v1/subscriptions', query_string={'sort_by': field, 'sort_direction': direction})
            assert response.status_code == 200
            assert [row['id'] for row in response.json['items']] == expected, (field, direction)
            for page, record_id in enumerate(expected, 1):
                response = client.get('/api/v1/subscriptions', query_string={
                    'sort_by': field, 'sort_direction': direction, 'page_size': 1, 'page': page,
                })
                assert response.status_code == 200
                assert response.json['total'] == 2
                assert [row['id'] for row in response.json['items']] == [record_id]
    for params in ({'sort_by': 'invalid'}, {'sort_by': 'name', 'sort_direction': 'invalid'}):
        assert client.get('/api/v1/subscriptions', query_string=params).status_code == 400


@pytest.mark.parametrize("typ", INVESTMENT_TYPES)
@pytest.mark.parametrize("amount", ["5", "-5", "0"])
def test_returns_are_rejected(app, typ, amount):
    investment = account(typ=typ)
    with pytest.raises(ApiError, match="Choose Income, Expense, or Transfer"):
        transaction(investment.id, investment.id, amount, typ="Return")
    checking = account("Contribution source")
    with pytest.raises(ApiError, match="Unsupported subscription transaction type"):
        save_record("subscription", {"name": "Unsupported Return", "type": "Return",
            "source_account_id": investment.id, "destination_account_id": checking.id,
            "amount": "5", "start_date": "2025-01-01"}, None)
    assert account_balance(investment.id) == Decimal("100")
def test_close_account_preserves_history_and_reporting(app):
    from whc.analytics import balance_summary, transaction_records, summarize
    checking = account()
    spent = transaction(checking.id, system_id("expense"), "100", "2025-01-10", "Expense")
    save_record("account", {"closed_on": "2025-01-10"}, None, checking.id, checking.revision)
    assert not checking.deleted
    assert checking in list_records("account")
    assert get_record("transaction", spent.id).data["amount"] == "100"
    assert balance_summary(date(2025, 1, 9))["net_worth"] == "100"
    rows = transaction_records({"start": "2025-01-01", "end": "2025-01-31", "account_id": checking.id})
    assert summarize(rows)["summary"]["expenses"] == "100"
    assert_balanced()


@pytest.mark.parametrize("opening", ["100", "-100", "0.01"])
def test_close_account_requires_exact_zero_balance(app, opening):
    checking = account(opening=opening)
    with pytest.raises(ApiError, match="net balance of zero"), db.session.begin_nested():
        save_record("account", {"closed_on": "2025-01-10"}, None, checking.id, checking.revision)
    assert not checking.data.get("closed_on")


def test_close_account_rejects_later_activity_even_when_net_zero(app):
    checking, other = account(opening="0"), account("Other")
    transaction(other.id, checking.id, "10", "2025-01-11")
    transaction(checking.id, other.id, "10", "2025-01-12")
    with pytest.raises(ApiError, match="all existing account activity"), db.session.begin_nested():
        save_record("account", {"closed_on": "2025-01-10"}, None, checking.id, checking.revision)


@pytest.mark.parametrize("closed_on", ["2024-12-31", "invalid", "", False])
def test_close_account_validates_date(app, closed_on):
    checking = account(opening="0")
    with pytest.raises(ApiError):
        save_record("account", {"closed_on": closed_on}, None, checking.id, checking.revision)


def test_archived_account_rejects_new_transactions_on_both_sides(app):
    checking, other = account(opening="0"), account("Other")
    save_record("account", {"closed_on": "2025-01-10"}, None, checking.id, checking.revision)
    for source, dest in [(other, checking), (checking, other)]:
        for when in ("2025-01-09", "2025-01-10", "2025-01-11"):
            with pytest.raises(ApiError):
                transaction(source.id, dest.id, "10", when)
    assert account_balance(checking.id) == 0


@pytest.mark.parametrize("field,value", [
    ("amount", "9"), ("destination_amount", "9"), ("date", "2025-01-09"),
    ("currency", "EUR"), ("destination_currency", "EUR"),
    ("fx_rate", "2"), ("destination_fx_rate", "2"),
    ("source_account_id", "other"), ("destination_account_id", "other"),
])
@pytest.mark.parametrize("archived_side", ["source", "destination"])
def test_archived_transaction_financial_fields_are_locked(app, field, value, archived_side):
    checking, other = account(), account("Other")
    spent = transaction(checking.id, other.id, "100", "2025-01-10")
    archived = checking if archived_side == "source" else other
    if archived_side == "destination":
        transaction(other.id, checking.id, "200", "2025-01-10")
    save_record("account", {"closed_on": "2025-01-10"}, None, archived.id, archived.revision)
    if value == "other":
        value = account("Replacement", "0").id
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "1.2"}, None)
    with pytest.raises(ApiError), db.session.begin_nested():
        save_record("transaction", {field: value}, None, spent.id, spent.revision)
    assert account_balance(archived.id) == 0


def test_archived_transaction_metadata_remains_editable(app):
    checking = account()
    spent = transaction(checking.id, system_id("expense"), "100", "2025-01-10", "Expense")
    save_record("account", {"closed_on": "2025-01-10"}, None, checking.id, checking.revision)
    category = save_record("category", {"name": "Food"}, None)
    tag = save_record("tag", {"name": "Reviewed"}, None)
    saved = save_record("transaction", {
        "description": "Updated", "category_id": category.id, "tag_ids": [tag.id],
        "notes": "Reviewed receipt", "amount": "100.00",
    }, None, spent.id, spent.revision)
    assert saved.data["description"] == "Updated"
    assert saved.data["category_id"] == category.id
    assert saved.data["tag_ids"] == [tag.id]
    assert saved.data["notes"] == "Reviewed receipt"
    assert saved.data["date"] == "2025-01-10"
    assert account_balance(checking.id) == 0
    assert_balanced()


def test_existing_transaction_cannot_move_into_archived_account(app):
    checking, other, archived = account(), account("Other"), account("Archived", "0")
    saved = transaction(checking.id, other.id)
    save_record("account", {"closed_on": "2025-01-10"}, None, archived.id, archived.revision)
    for field in ("source_account_id", "destination_account_id"):
        with pytest.raises(ApiError, match="archived accounts"), db.session.begin_nested():
            save_record("transaction", {field: archived.id}, None, saved.id, saved.revision)

@pytest.mark.parametrize("side", ["source", "destination"])
def test_transaction_opening_date_applies_to_creation_and_edits(app, side):
    earlier, later = account(), account("Later")
    save_record("account", {"opening_date": "2025-01-05"}, None, later.id, later.revision)
    source, destination = (later, earlier) if side == "source" else (earlier, later)
    with pytest.raises(ApiError, match="opened on"), db.session.begin_nested():
        transaction(source.id, destination.id, when="2025-01-04")
    saved = transaction(source.id, destination.id, when="2025-01-05")
    with pytest.raises(ApiError, match="opened on"), db.session.begin_nested():
        save_record("transaction", {"date": "2025-01-04"}, None, saved.id, saved.revision)
    saved = save_record("transaction", {"date": "2025-01-06"}, None, saved.id, saved.revision)
    newest = account("Newest")
    save_record("account", {"opening_date": "2025-01-07"}, None, newest.id, newest.revision)
    with pytest.raises(ApiError, match="opened on"), db.session.begin_nested():
        save_record("transaction", {f"{side}_account_id": newest.id}, None, saved.id, saved.revision)


def test_closed_account_blocks_later_valuations_and_reconciliations(app):
    from whc.ledger import reconcile_account
    checking = account(opening="0", typ="Brokerage")
    save_record("account", {"closed_on": "2025-01-10"}, None, checking.id, checking.revision)
    with pytest.raises(ApiError, match="was closed on"):
        save_record("valuation", {"account_id": checking.id, "date": "2025-01-11", "amount": "20"}, None)
    with pytest.raises(ApiError, match="was closed on"):
        reconcile_account(checking.id, "20", "2025-01-11", None, checking.revision)


def test_remove_unused_account_voids_zero_opening(app):
    unused = account(opening="0")
    opening = get_record("transaction", system_id("journal/opening/" + unused.id))
    void_record("account", unused.id, None, unused.revision)
    assert unused.deleted and opening.deleted
    assert not db.session.scalar(db.select(Posting.id).where(Posting.account_id == unused.id))
    with pytest.raises(ApiError, match="not found"):
        get_record("account", unused.id)


def test_remove_account_retains_real_history(app):
    funded = account()
    with pytest.raises(ApiError, match="ledger history"):
        void_record("account", funded.id, None, funded.revision)
    unused = account("Unused", "0")
    tx = transaction(funded.id, unused.id)
    void_record("transaction", tx.id, None, tx.revision)
    with pytest.raises(ApiError, match="ledger history"):
        void_record("account", unused.id, None, unused.revision)


@pytest.mark.parametrize("kind,data", [
    ("subscription", {"name": "Bill", "destination_account_id": system_id("expense"), "amount": "10", "start_date": "2025-01-01"}),
    ("scenario", {"name": "Plan", "flows": []}),
    ("rule", {"name": "Match", "conditions": [], "actions": {"notes": "Matched"}}),
])
def test_remove_unused_account_rejects_active_references(app, kind, data):
    unused = account(opening="0")
    data = {**data}
    if kind == "subscription":
        data["source_account_id"] = unused.id
    elif kind == "scenario":
        data["flows"] = [{"account_id": unused.id, "date": "2027-01-01", "amount": "1"}]
    else:
        data["conditions"] = [{"field": "source_account_id", "operator": "eq", "value": unused.id}]
    linked = save_record(kind, data, None)
    with pytest.raises(ApiError, match="referenced"):
        void_record("account", unused.id, None, unused.revision)
    void_record(kind, linked.id, None, linked.revision)
    assert void_record("account", unused.id, None, unused.revision).deleted


def test_account_number_preserves_leading_zeros_and_validates(app):
    saved = save_record("account", {"name": "Numbered", "type": "Checking", "account_number": " 001234 "}, None)
    assert saved.data["account_number"] == "001234"
    saved = save_record("account", {"account_number": ""}, None, saved.id, saved.revision)
    assert saved.data["account_number"] is None
    with pytest.raises(ApiError, match="account_number must be text"):
        save_record("account", {"name": "Invalid", "type": "Checking", "account_number": 1234}, None)


def test_optional_account_description(app):
    saved = save_record("account", {"name": "Home", "type": "Asset", "description": " Primary residence\nEstimated market value "}, None)
    assert saved.data["description"] == "Primary residence\nEstimated market value"
    saved = save_record("account", {"name": "House"}, None, saved.id, saved.revision)
    assert saved.data["description"] == "Primary residence\nEstimated market value"
    saved = save_record("account", {"description": ""}, None, saved.id, saved.revision)
    assert saved.data["description"] == ""
    for invalid in (123, False, [], "x" * 10001):
        with pytest.raises(ApiError, match="description must be text"):
            save_record("account", {"description": invalid}, None, saved.id, saved.revision)


def test_account_type_can_change_within_class_after_transactions(app):
    checking, savings = account(), account("Savings", "0", typ="Savings")
    transaction(checking.id, savings.id)
    updated = save_record("account", {"type": "Savings"}, None, checking.id, checking.revision)
    assert updated.data["type"] == "Savings"
    assert updated.data["account_class"] == "asset"
    assert account_balance(updated.id) == Decimal("90")
    with pytest.raises(ApiError, match="cannot change after"):
        save_record("account", {"type": "Credit Card"}, None, checking.id, checking.revision)


def test_unused_account_can_change_currency_and_class(app):
    unused = account(opening="0")
    updated = save_record("account", {"type": "Credit Card", "currency": "EUR", "currency_change": "keep"}, None, unused.id, unused.revision)
    assert updated.data["account_class"] == "liability"
    assert updated.data["currency"] == "EUR"
    assert account_balance(updated.id) == 0


def test_transaction_currency_is_independent_and_defaults_to_source(app):
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "2"}, None)
    checking = account()
    explicit = transaction(checking.id, system_id("expense"), typ="Expense", currency="EUR")
    assert explicit.data["currency"] == "EUR"
    assert explicit.data["usd_amount"] == "20"
    assert account_balance(checking.id) == Decimal("80")
    defaulted = transaction(checking.id, system_id("expense"), typ="Expense")
    assert defaulted.data["currency"] == "USD"
    assert account_balance(checking.id) == Decimal("70")
    assert_balanced()


@pytest.mark.parametrize("choice,expected,tx_currency,usd", [
    ("keep", "45", "USD", "10"), ("relabel", "90", "EUR", "20"),
])
def test_change_account_currency_preserves_amounts(app, choice, expected, tx_currency, usd):
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "2"}, None)
    checking = account()
    tx = transaction(checking.id, system_id("expense"), typ="Expense")
    save_record("account", {"currency": "EUR", "currency_change": choice}, None, checking.id, checking.revision)
    assert tx.data["currency"] == tx_currency
    assert tx.data["amount"] == "10"
    assert tx.data["usd_amount"] == usd
    assert account_balance(checking.id) == Decimal(expected)
    save_record("transaction", {"notes": "Edited after currency change"}, None, tx.id, tx.revision)
    assert account_balance(checking.id) == Decimal(expected)
    new = transaction(checking.id, system_id("expense"), "1", typ="Expense")
    assert new.data["currency"] == "EUR"
    assert account_balance(checking.id) == Decimal(expected) - 1
    assert_balanced()


def test_currency_change_requires_explicit_choice(app):
    checking = account(opening="0")
    with pytest.raises(ApiError) as error:
        save_record("account", {"currency": "EUR"}, None, checking.id, checking.revision)
    assert error.value.code == "currency_choice_required"


def test_legacy_account_import_remains_idempotent(app):
    from whc.exchange import classify
    checking = account()
    legacy = checking.to_dict()
    legacy.pop("account_number")
    legacy.pop("opening_currency")
    assert classify("account", legacy)[0] == "skip"


@pytest.mark.parametrize("choice,expected", [("keep", "45"), ("relabel", "90")])
def test_reconciliation_retains_or_relabels_currency(app, choice, expected):
    from whc.ledger import reconcile_account
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "2"}, None)
    checking = account()
    journal = reconcile_account(checking.id, "90", "2025-01-05", None, checking.revision)
    save_record("account", {"currency": "EUR", "currency_change": choice}, None, checking.id, checking.revision)
    assert account_balance(checking.id) == Decimal(expected)
    assert journal.data["amount"] == "-10"
    assert journal.data["currency"] == ("USD" if choice == "keep" else "EUR")
    assert_balanced()


def test_destination_currency_is_independent_of_account_currency(app):
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "2"}, None)
    source, destination = account(), account("Savings", "0", typ="Savings")
    tx = transaction(source.id, destination.id, "10", destination_currency="EUR")
    assert tx.data["destination_amount"] == "5.00"
    assert account_balance(destination.id) == Decimal("10")
    save_record("account", {"currency": "EUR", "currency_change": "relabel"}, None, destination.id, destination.revision)
    assert tx.data["currency"] == "USD" and tx.data["destination_currency"] == "EUR"
    assert tx.data["amount"] == "10" and Decimal(tx.data["destination_amount"]) == 5
    assert account_balance(destination.id) == 5
    assert_balanced()


def test_kept_currency_posting_snapshots_survive_rate_edits_and_valuations(app):
    rate = save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "2"}, None)
    checking = account(typ="Brokerage")
    valuation = save_record("valuation", {"account_id": checking.id, "date": "2025-02-01", "amount": "120"}, None)
    save_record("account", {"currency": "EUR", "currency_change": "keep"}, None, checking.id, checking.revision)
    assert valuation.data["currency"] == "USD"
    assert account_balance(checking.id) == Decimal("60")
    save_record("rate", {"rate": "3"}, None, rate.id, rate.revision)
    save_record("account", {"name": "Renamed"}, None, checking.id, checking.revision)
    assert account_balance(checking.id) == Decimal("60")
    assert_balanced()


def test_double_entry_income_expense_transfer_liability(app):
    checking, savings = account(), account("Savings", "0", typ="Savings")
    debt = account("Card", "50", typ="Credit Card")
    transaction(system_id("income"), checking.id, "100", typ="Income")
    transaction(checking.id, system_id("expense"), "20", typ="Expense")
    transaction(checking.id, savings.id, "30")
    repayment = transaction(checking.id, debt.id, "10")
    history = balance_history(debt, transaction_ids={repayment.id})
    assert Decimal(history["start_balance"]) == 50
    assert Decimal(history["events"][0]["change"]) == -10
    assert account_balance(checking.id) == Decimal("140")
    assert account_balance(savings.id) == Decimal("30")
    assert account_balance(debt.id) == Decimal("-40")
    assert Decimal(public_record(debt)["balance"]) == Decimal("40")
    assert_balanced()


def test_fx_exact_precision_and_snapshots(app):
    rate = save_record("rate", {"currency": "ETH", "date": "2025-01-01", "rate": "3000"}, None)
    checking, wallet = account(), account("ETH", "0", "ETH", "Crypto Cold Wallet")
    tx = transaction(checking.id, wallet.id, "0.01")
    assert tx.data["destination_amount"] == "0.000003333333333333"
    assert account_balance(wallet.id) == Decimal("0.000003333333333333")
    postings = db.session.scalars(db.select(Posting).where(Posting.transaction_id == tx.id)).all()
    assert len(postings) == 3
    save_record("rate", {"rate": "4000"}, None, rate.id, rate.revision)
    save_record("transaction", {"notes": "Updated note"}, None, tx.id, tx.revision)
    assert tx.data["destination_fx_rate"] == "3000"
    assert_balanced()


def test_absolute_valuations_replay_after_retroactive_contribution(app):
    investment = account("Brokerage", "100", typ="Brokerage")
    checking = account()
    valuation = save_record("valuation", {"account_id": investment.id, "date": "2025-01-31", "amount": "110"}, None)
    adjustment = get_record("transaction", system_id("journal/valuation/" + valuation.id))
    assert Decimal(adjustment.data["amount"]) == Decimal("10")
    transaction(checking.id, investment.id, "20", "2025-01-15")
    assert Decimal(adjustment.data["amount"]) == Decimal("-10")
    assert account_balance(investment.id) == Decimal("110")
    assert_balanced()


@pytest.mark.parametrize("typ", ["Expense", "Income", "Transfer"])
@pytest.mark.parametrize("value", ["-5", "0"])
def test_other_transaction_amounts_must_stay_positive(app, typ, value):
    checking, savings = account(), account("Savings", "0", typ="Savings")
    source, destination = {
        "Expense": (checking.id, system_id("expense")),
        "Income": (system_id("income"), checking.id),
        "Transfer": (checking.id, savings.id),
    }[typ]
    with pytest.raises(ApiError, match="greater than zero"):
        transaction(source, destination, value, typ=typ)
    with pytest.raises(ApiError, match="greater than zero"):
        transaction(source, destination, "5", typ=typ, destination_amount=value)
    with pytest.raises(ApiError, match="different accounts"):
        transaction(checking.id, checking.id, "5", typ=typ)


def test_revision_conflict_and_edit_changes_both_postings(app):
    source, dest = account(), account("Savings", "0", typ="Savings")
    tx = transaction(source.id, dest.id)
    old_revision = tx.revision
    save_record("transaction", {"amount": "12"}, None, tx.id, old_revision)
    assert account_balance(source.id) == Decimal("88")
    assert account_balance(dest.id) == Decimal("12")
    with pytest.raises(ApiError) as error:
        save_record("transaction", {"amount": "14"}, None, tx.id, old_revision)
    assert error.value.code == "revision_conflict"
    assert db.session.scalar(db.select(db.func.count()).select_from(AuditEvent)) > 0
    assert_balanced()


def test_rules_subscription_unique_claim_and_month_end(app):
    checking = account()
    category = save_record("category", {"name": "Internet"}, None)
    sub = save_record("subscription", {"name": "Internet", "type": "Expense", "source_account_id": checking.id,
                        "destination_account_id": system_id("expense"), "amount": "10", "start_date": "2025-01-31",
                        "frequency": "monthly", "interval": 1, "day_tolerance": 3}, None)
    save_record("rule", {"name": "Classify Internet", "conditions": [{"field": "description", "operator": "contains", "value": "Example"}],
                         "actions": {"category_id": category.id}}, None)
    tx = transaction(checking.id, system_id("expense"), "10", "2025-02-28", "Expense")
    assert tx.data["category_id"] == category.id
    assert tx.data["subscription_id"] == sub.id
    assert tx.data["subscription_date"] == "2025-02-28"
    second = transaction(checking.id, system_id("expense"), "10", "2025-02-28", "Expense")
    assert not second.data.get("subscription_id")
    save_record("transaction", {"subscription_id": None}, None, tx.id, tx.revision)
    assert not tx.data.get("subscription_id")
    assert not tx.data.get("subscription_date")
    assert occurrences(sub.data, date(2025, 1, 1), date(2025, 3, 31)) == [date(2025, 1, 31), date(2025, 2, 28), date(2025, 3, 31)]


@pytest.mark.parametrize("when", ["2025-02-01", "2025-02-20"])
def test_explicit_subscription_occurrence_allows_other_account_and_payment_date(app, when):
    default = account("Default")
    other = account("Other")
    sub = save_record("subscription", dict(name="Internet", type="Expense",
        source_account_id=default.id, destination_account_id=system_id("expense"),
        amount="10", start_date="2025-01-01", frequency="monthly"), None)
    # Automatic matching still requires the configured account.
    unmatched = transaction(other.id, system_id("expense"), "10", when, "Expense")
    assert not unmatched.data.get("subscription_id")
    linked = save_record("transaction", {"subscription_id": sub.id, "subscription_date": "2025-02-01"},
        None, unmatched.id, unmatched.revision)
    assert linked.data["source_account_id"] == other.id
    assert linked.data["date"] == when
    assert linked.data["subscription_date"] == "2025-02-01"
    # Updating the payment account must also preserve the manual occurrence.
    linked = save_record("transaction", {"source_account_id": default.id}, None, linked.id, linked.revision)
    assert linked.data["subscription_date"] == "2025-02-01"
    with pytest.raises(ApiError) as conflict:
        transaction(other.id, system_id("expense"), "10", when, "Expense",
            subscription_id=sub.id, subscription_date="2025-02-01")
    assert conflict.value.code == "subscription_conflict"


def test_import_snapshot_preserved_and_float_rejected(app):
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "2"}, None)
    euros = save_record("account", {"name": "Euros", "type": "Savings", "currency": "EUR", "opening_balance": "10", "opening_date": "2025-01-01", "opening_fx_rate": "1.5"}, None, origin="import", preserve_modified=True)
    assert euros.data["opening_fx_rate"] == "1.5"
    dollars = account()
    tx = save_record("transaction", {"source_account_id": euros.id, "destination_account_id": dollars.id,
                  "amount": "1", "destination_amount": "1.5", "date": "2025-01-05", "type": "Transfer", "description": "Imported",
                  "fx_rate": "1.5", "destination_fx_rate": "1"}, None, origin="import", apply_rules=False, preserve_modified=True)
    assert tx.data["usd_amount"] == "1.5"
    with pytest.raises(ApiError):
        transaction(euros.id, dollars.id, 0.1)


def test_auth_csrf_and_maintenance(app, tmp_path):
    client = app.test_client()
    assert client.get("/api/v1/accounts").status_code == 401
    response = client.post("/api/v1/auth/setup", json={"username": "owner", "password": "correct-horse-battery"})
    assert response.status_code == 201
    token = response.json["csrf_token"]
    assert client.post("/api/v1/categories", json={"name": "Food"}).status_code == 403
    response = client.post("/api/v1/categories", json={"name": "Food"}, headers={"X-CSRF-Token": token})
    assert response.status_code == 201
    assert client.post("/api/v1/categories", json={"name": "Food"}, headers={"X-CSRF-Token": token, "Origin": "https://evil.example"}).status_code == 403
    forwarded = {"X-CSRF-Token": token, "X-Forwarded-Host": "budget.example:3000", "X-Forwarded-Proto": "https", "Origin": "https://budget.example:3000"}
    assert client.post("/api/v1/categories", json={"name": "Through proxy"}, headers=forwarded).status_code == 201
    assert client.post("/api/v1/categories", json={"name": "Bad origin"}, headers={**forwarded, "Origin": "https://evil.example"}).status_code == 403
    (tmp_path / ".maintenance").write_text("maintenance")
    assert client.get("/api/health").status_code == 200
    assert client.post("/api/v1/categories", json={"name": "Blocked"}, headers={"X-CSRF-Token": token}).status_code == 503


def test_account_combinations_refund_and_fee_validation(app):
    checking = account()
    with pytest.raises(ApiError):
        transaction(checking.id, system_id("expense"), typ="Transfer")
    with pytest.raises(ApiError):
        transaction(system_id("expense"), checking.id, typ="Expense")
    refund = transaction(system_id("expense"), checking.id, typ="Expense", is_refund=True)
    assert refund.data["is_refund"] is True
    fee = transaction(checking.id, system_id("expense"), typ="Expense", investment_fee=True)
    assert fee.data["investment_fee"] is True
    with pytest.raises(ApiError):
        transaction(system_id("income"), checking.id, typ="Return", investment_fee=True)
    assert_balanced()


def test_missing_rates_and_same_currency_edit_retains_snapshot(app):
    euros = account("Euro checking", "0", "EUR")
    euro_savings = account("Euro savings", "0", "EUR", "Savings")
    with pytest.raises(ApiError) as error:
        transaction(euros.id, euro_savings.id)
    assert error.value.code == "missing_rate"
    rate = save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "1.1"}, None)
    tx = transaction(euros.id, euro_savings.id)
    save_record("rate", {"rate": "1.2"}, None, rate.id, rate.revision)
    save_record("transaction", {"amount": "20"}, None, tx.id, tx.revision)
    assert Decimal(tx.data["usd_amount"]) == Decimal("22")
    assert Decimal(tx.data["destination_usd_amount"]) == Decimal("22")
    assert Decimal(tx.data["destination_amount"]) == Decimal("20")
    assert_balanced()


def test_changing_destination_rebuilds_both_valuation_series(app):
    checking, first, second = account(), account("First", typ="Brokerage"), account("Second", typ="Brokerage")
    tx = transaction(checking.id, first.id, "20", "2025-01-15")
    v1 = save_record("valuation", {"account_id": first.id, "date": "2025-01-31", "amount": "130"}, None)
    v2 = save_record("valuation", {"account_id": second.id, "date": "2025-01-31", "amount": "105"}, None)
    save_record("transaction", {"destination_account_id": second.id}, None, tx.id, tx.revision)
    assert account_balance(first.id) == Decimal("130")
    assert account_balance(second.id) == Decimal("105")
    assert Decimal(get_record("transaction", system_id("journal/valuation/" + v1.id)).data["amount"]) == Decimal("30")
    assert Decimal(get_record("transaction", system_id("journal/valuation/" + v2.id)).data["amount"]) == Decimal("-15")
    assert_balanced()


def test_custom_currency_and_in_use_precision_protection(app):
    custom = save_record("currency", {"code": "PLN", "name": "Polish Zloty", "precision": 2}, None)
    save_record("rate", {"currency": "PLN", "date": "2025-01-01", "rate": "0.25"}, None)
    zloty = account("Poland", "100", "PLN", "Wallet")
    assert Decimal(public_record(zloty)["balance_usd"]) == Decimal("25")
    with pytest.raises(ApiError):
        save_record("currency", {"precision": 4}, None, custom.id, custom.revision)
    with pytest.raises(ApiError):
        void_record("currency", custom.id, None, custom.revision)


def test_rule_tag_condition_uses_uuid_membership(app):
    checking = account()
    tag = save_record("tag", {"name": "Household"}, None)
    category = save_record("category", {"name": "Shared"}, None)
    save_record("rule", {"name": "Tagged household expense", "conditions": [{"field": "tag_ids", "operator": "contains", "value": tag.id}],
                         "actions": {"category_id": category.id}}, None)
    matched = transaction(checking.id, system_id("expense"), typ="Expense", tag_ids=[tag.id])
    assert matched.data["category_id"] == category.id
    unmatched = transaction(checking.id, system_id("expense"), typ="Expense")
    assert unmatched.data.get("category_id") is None


def test_tombstone_transaction_can_refer_to_deleted_category(app):
    checking = account()
    category = save_record("category", {"name": "Old category"}, None)
    tx = transaction(checking.id, system_id("expense"), typ="Expense", category_id=category.id)
    void_record("transaction", tx.id, None, tx.revision)
    void_record("category", category.id, None, category.revision)
    exported = tx.to_dict()
    restored = save_record("transaction", exported, None, tx.id, tx.revision, origin="import", apply_rules=False, preserve_modified=True)
    assert restored.deleted
    assert db.session.scalar(db.select(db.func.count()).select_from(Posting).where(Posting.transaction_id == tx.id)) == 0


def test_concurrent_explicit_subscription_occurrence_claims(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    application = create_app({"TESTING": True, "DATABASE_URL": "sqlite:///" + str(tmp_path / "concurrent.db").replace("\\", "/"),
                              "DATA_DIR": str(tmp_path), "UPLOAD_DIR": str(tmp_path / "uploads"),
                              "BACKUP_DIR": str(tmp_path / "backups"), "COOKIE_SECURE": False})
    setup_client = application.test_client()
    assert setup_client.post("/api/v1/auth/setup", json={"username": "owner", "password": "correct-horse-battery"}).status_code == 201
    with application.app_context():
        checking = account()
        sub = save_record("subscription", {"name": "Only once", "source_account_id": checking.id,
                          "destination_account_id": system_id("expense"), "amount": "10", "start_date": "2025-01-31"}, None)
        payload = {"source_account_id": checking.id, "destination_account_id": system_id("expense"), "amount": "10",
                   "description": "Concurrent", "date": "2025-01-31", "type": "Expense", "subscription_id": sub.id,
                   "subscription_date": "2025-01-31"}
        db.session.commit()
    clients = [application.test_client(), application.test_client()]
    tokens = [client.post("/api/v1/auth/login", json={"username": "owner", "password": "correct-horse-battery"}).json["csrf_token"] for client in clients]
    def create(index):
        return clients[index].post("/api/v1/transactions", json=payload, headers={"X-CSRF-Token": tokens[index]}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(create, range(2)))
    assert sorted(statuses) == [201, 409]
    with application.app_context():
        assert len([t for t in list_records("transaction") if not t.data.get("system")]) == 1
        assert_balanced()
        db.session.remove()
        db.engine.dispose()


def test_migration_is_repeatable_and_preserves_records(tmp_path, monkeypatch):
    from pathlib import Path
    from alembic.config import Config
    from alembic import command
    database_url = "sqlite:///" + str(tmp_path / "migrated.db").replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    command.upgrade(config, "head")
    app_config = {"DATABASE_URL": database_url, "DATA_DIR": str(tmp_path), "UPLOAD_DIR": str(tmp_path / "uploads"),
                  "BACKUP_DIR": str(tmp_path / "backups"), "COOKIE_SECURE": False, "SECRET_KEY": "migration-test-secret"}
    application = create_app(app_config)
    with application.app_context():
        created = account("Survives rebuild")
        identity = created.id
        db.session.commit()
        db.session.remove()
        db.engine.dispose()
    command.upgrade(config, "head")
    application2 = create_app(app_config)
    assert application2.test_client().get("/api/health").status_code == 200
    with application2.app_context():
        assert get_record("account", identity).data["name"] == "Survives rebuild"
        assert account_balance(identity) == Decimal("100")
        db.session.remove()
        db.engine.dispose()


def test_public_account_excludes_future_postings_and_valuations(app, monkeypatch):
    from datetime import datetime as RealDatetime, timezone
    from whc.analytics import balance_summary
    class FrozenDatetime(RealDatetime):
        @classmethod
        def now(cls, tz=None):
            instant = RealDatetime(2026, 9, 16, 16, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr("whc.ledger.datetime", FrozenDatetime)
    checking = account()
    save_record("valuation", {"account_id": checking.id, "date": "2026-09-15", "amount": "95"}, None)
    transaction(checking.id, system_id("expense"), "10", "2026-09-16", "Expense")
    transaction(checking.id, system_id("expense"), "30", "2026-09-17", "Expense")
    save_record("valuation", {"account_id": checking.id, "date": "2026-09-17", "amount": "999"}, None)
    row = public_record(checking)
    dashboard_row = next(r for r in balance_summary(date(2026, 9, 16))["accounts"] if r["id"] == checking.id)
    assert Decimal(row["balance"]) == Decimal("85")
    assert row["balance"] == dashboard_row["balance"]
    assert row["balance_usd"] == dashboard_row["balance_usd"]
    assert row["as_of"] == "2026-09-16"
    assert row["valuation_date"] == "2026-09-15"


def test_balance_history_includes_hidden_activity_and_replays_edits(app):
    client = app.test_client()
    client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'})
    checking = account()
    other = account("Savings")
    transaction(checking.id, other.id, "5", "2025-01-02")
    first = transaction(checking.id, other.id, "10", "2025-01-03")
    transaction(other.id, checking.id, "3", "2025-01-04")
    second = transaction(checking.id, other.id, "1", "2025-01-04")
    save_record("valuation", {"account_id": checking.id, "date": "2025-01-04", "amount": "90"}, None)
    last = transaction(other.id, checking.id, "2", "2025-01-05")
    db.session.commit()
    url = f"/api/v1/accounts/{checking.id}/balance-history"
    chart = client.get(url + "?start=2025-01-03&end=2025-01-04").json
    assert Decimal(chart["start_balance"]) == 95
    assert [Decimal(e["change"]) for e in chart["events"]] == [-10, 3, -1, 3]
    page = url + f"?transaction_ids={last.id},{second.id},{first.id}"
    result = client.get(page).json
    assert Decimal(result["start_balance"]) == 95
    assert [e["id"] for e in result["events"]] == [first.id, second.id, last.id]
    assert [Decimal(e["change"]) for e in result["events"]] == [-10, 2, 5]
    save_record("transaction", {"amount": "12", "destination_amount": "12"}, None, first.id, first.revision)
    db.session.commit()
    edited = client.get(page).json
    assert [Decimal(e["change"]) for e in edited["events"]] == [-12, 2, 7]
    assert client.get(url + "?start=2025-01-05&end=2025-01-01").status_code == 400
    assert client.get(url + "?transaction_ids=missing").status_code == 409


def test_public_account_fx_uses_household_calendar_date(app, monkeypatch):
    from datetime import datetime as RealDatetime, timezone
    class FrozenDatetime(RealDatetime):
        @classmethod
        def now(cls, tz=None):
            instant = RealDatetime(2026, 9, 17, 1, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    class HostDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 9, 17)
    monkeypatch.setattr("whc.ledger.datetime", FrozenDatetime)
    monkeypatch.setattr("whc.ledger.date", HostDate)
    save_record("rate", {"currency": "EUR", "date": "2025-01-01", "rate": "1"}, None)
    save_record("rate", {"currency": "EUR", "date": "2026-09-16", "rate": "2"}, None)
    save_record("rate", {"currency": "EUR", "date": "2026-09-17", "rate": "3"}, None)
    euros = account("Euros", "10", "EUR")
    app.config["HOUSEHOLD_TIMEZONE"] = "America/New_York"
    row = public_record(euros)
    assert row["as_of"] == "2026-09-16"
    assert Decimal(row["balance_usd"]) == Decimal("20")
    app.config["HOUSEHOLD_TIMEZONE"] = "Asia/Tokyo"
    row = public_record(euros)
    assert row["as_of"] == "2026-09-17"
    assert Decimal(row["balance_usd"]) == Decimal("30")


def test_zero_foreign_balance_known_without_fx_and_derived_fields_not_saved(app):
    euros = account("Empty Euros", "0", "EUR")
    row = public_record(euros)
    assert row["balance_usd"] == "0"
    assert row["signed_balance_usd"] == "0"
    assert row["missing_rate"] is False
    assert row["valuation_date"] is None
    updated = save_record("account", {**row, "notes": "Keep native account information"}, None, euros.id, euros.revision)
    assert not {"as_of", "valuation_date", "missing_rate", "balance", "balance_usd"} & set(updated.data)


def test_multiple_selections_match_transactions_reports_and_exports(app):
    import csv
    import io
    client = app.test_client()
    client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'})
    checking = account()
    cats = [save_record('category', {'name': name}, None) for name in ('Food', 'Travel', 'Other')]
    tags = [save_record('tag', {'name': name}, None) for name in ('Personal', 'Shared', 'Other')]
    txs = [transaction(checking.id, system_id('expense'), typ='Expense', category_id=cat.id, tag_ids=[tag.id]) for cat, tag in zip(cats, tags)]
    db.session.commit()
    filters = dict(start='2025-01-01', end='2025-01-31', category_id=','.join(cat.id for cat in cats[:2]), tag_id=','.join(tag.id for tag in tags[:2]))
    listed = client.get('/api/v1/transactions', query_string=filters).json['items']
    expected = {tx.id for tx in txs[:2]}
    assert {row['id'] for row in listed} == expected
    report = client.get('/api/v1/reports/data', query_string=filters).json
    assert {row['id'] for row in report['transactions']} == expected
    exported = client.get('/api/v1/reports/csv', query_string=filters)
    assert {row['id'] for row in csv.DictReader(io.StringIO(exported.data.decode('utf-8-sig')))} == expected
    # OR within a selection, AND across independent filters.
    narrowed = client.get('/api/v1/transactions', query_string={**filters, 'tag_id': tags[1].id}).json
    assert [row['id'] for row in narrowed['items']] == [txs[1].id]
    # Subscription filters use the same OR semantics without altering single-ID queries.
    txs[0].data = {**txs[0].data, 'subscription_id': 'one'}
    txs[1].data = {**txs[1].data, 'subscription_id': 'two'}
    db.session.commit()
    selected = {**filters, 'subscription_id': 'one,two'}
    assert {row['id'] for row in client.get('/api/v1/transactions', query_string=selected).json['items']} == expected
    assert {row['id'] for row in client.get('/api/v1/reports/data', query_string=selected).json['transactions']} == expected


def test_report_pdf_excludes_audit_history(app):
    from whc.reports import report_data, build_pdf
    from pypdf import PdfReader
    report = report_data({'start': '2025-01-01', 'end': '2025-01-31'})
    report['audit'] = [{'created_at': '2025-01-01T00:00:00Z', 'kind': 'secret-audit-marker', 'action': 'create', 'actor_name': 'Actor'}]
    text = '\n'.join(page.extract_text() for page in PdfReader(build_pdf(report)).pages)
    assert 'Transactions' in text
    assert 'Change history' not in text
    assert 'secret-audit-marker' not in text


def test_attachment_preview_is_inline_private_and_keeps_download(app):
    import io
    client = app.test_client()
    setup = client.post('/api/v1/auth/setup', json={'username': 'owner', 'password': 'correct-horse-battery'})
    headers = {'X-CSRF-Token': setup.json['csrf_token']}
    tx = transaction(account().id, system_id('expense'), typ='Expense')
    db.session.commit()
    for filename, payload, inline in [('receipt.png', b'\x89PNG\r\n\x1a\nimage', True), ('receipt.pdf', b'%PDF-document', False)]:
        uploaded = client.post('/api/v1/attachments', data={'transaction_id': tx.id, 'file': (io.BytesIO(payload), filename)}, headers=headers)
        assert uploaded.status_code == 201
        url = '/api/v1/attachments/' + uploaded.json['id']
        assert client.get(url).headers['Content-Disposition'].startswith('attachment;')
        preview = client.get(url + '?preview=true')
        assert preview.status_code == 200
        assert preview.headers['Content-Disposition'].startswith('inline;' if inline else 'attachment;')
        assert 'no-store' in preview.headers['Cache-Control']
        assert preview.headers['X-Content-Type-Options'] == 'nosniff'
        assert app.test_client().get(url + '?preview=true').status_code == 401
