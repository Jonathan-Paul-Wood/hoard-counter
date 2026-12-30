from datetime import date
from decimal import Decimal
from flask import Blueprint, current_app, g, jsonify, request

from .auth import login_required, admin_required
from .models import db, Posting
from .ledger import (get_record, list_records, public_record, save_record, void_record,
                     apply_transaction_rules, reconcile_account, _link_subscription, balance_history)
from .recurrence import occurrences
from .validation import ApiError, ACCOUNT_TYPES, INVESTMENT_TYPES, TRANSACTION_TYPES, currency_definitions, date_string

bp = Blueprint("resources", __name__)
RESOURCE_KINDS = {"accounts": "account", "transactions": "transaction", "categories": "category", "tags": "tag",
                  "subscriptions": "subscription", "rules": "rule", "budgets": "budget", "rates": "rate",
                  "valuations": "valuation", "scenarios": "scenario", "currencies": "currency", "wishlists": "wish"}

SORT_FIELDS = {
    'wish': ('name', 'end_date', 'amount', 'category'),
    'transaction': ('description', 'date', 'category', 'account', 'amount'),
    'valuation': ('account_id', 'date', 'amount'),
    'subscription': ('name', 'amount', 'frequency', 'start_date', 'end_date', 'type'),
}


def sort_records(records, kind, field, direction):
    if field not in SORT_FIELDS.get(kind, ()):
        raise ApiError('Unsupported sort column')
    if direction not in ('asc', 'desc'):
        raise ApiError('sort_direction must be asc or desc')
    accounts = {r.id: r.data.get('name', '—') for r in list_records('account')}
    categories = {r.id: r.data.get('name', 'Uncategorized') for r in list_records('category')}

    def key(record):
        row = record.data
        if field == 'amount':
            amount = Decimal(row['amount'])
            return amount.copy_negate() if kind == 'transaction' and row['type'] == 'Expense' and not row.get('is_refund') else amount
        if field == 'account_id':
            return accounts.get(row.get('account_id'), row.get('account_id', '')).casefold()
        if field == 'account':
            account_id = row.get('destination_account_id') if row['type'] == 'Income' else row.get('source_account_id')
            return accounts.get(account_id, '—').casefold()
        if field == 'category':
            return categories.get(row.get('category_id'), 'Uncategorized').casefold()
        if field == 'frequency':
            return (row.get('frequency', '').casefold(), row.get('interval', 1))
        return str(row.get(field) or '').casefold()

    # Stable ID ordering keeps tied values consistent across pages.
    return sorted(sorted(records, key=lambda r: r.id), key=key, reverse=direction == 'desc')


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Request body must be a JSON object")
    return data


def kind_for(resource):
    if resource not in RESOURCE_KINDS:
        raise ApiError("Resource not found", 404, "not_found")
    return RESOURCE_KINDS[resource]


@bp.get("/meta")
@login_required
def metadata():
    return jsonify(account_types=ACCOUNT_TYPES, investment_account_types=INVESTMENT_TYPES, transaction_types=TRANSACTION_TYPES,
                   account_classes=["asset", "liability", "income", "expense", "equity"],
                   currencies=currency_definitions(),
                   timezone=current_app.config.get("HOUSEHOLD_TIMEZONE", "America/New_York"), default_currency="USD")


def filtered_records(kind, args):
    records = list_records(kind)
    if kind == "transaction" and args.get("include_system") != "true":
        records = [record for record in records if not record.data.get("system")]
    query = args.get("q", "").casefold()
    if query:
        fields = ("name", "description", "notes", "account_number") if kind == "account" else ("name", "description", "notes")
        if kind == 'valuation':
            account_names = {record.id: record.data.get('name', '') for record in list_records('account')}
            records = [record for record in records if query in ' '.join([
                account_names.get(record.data.get('account_id'), ''),
                *(str(record.data.get(key) or '') for key in ('date', 'amount', 'currency', 'notes'))]).casefold()]
        else:
            records = [record for record in records if query in " ".join(str(record.data.get(k) or "") for k in fields).casefold()]
    for field in ("category_id", "subscription_id", "budget_id", "wish_id", "type", "account_class", "currency", "month"):
        if kind == "transaction" and field == "type" and args.get(field) == "Refund":
            records = [r for r in records if r.data.get("is_refund") is True]
        elif args.get(field):
            records = [r for r in records if (r.data.get(field) in args[field].split(",") if field in ("category_id", "subscription_id") else r.data.get(field) == args[field])]
    if args.get("tag_id"):
        records = [r for r in records if set(args["tag_id"].split(",")).intersection(r.data.get("tag_ids", []))]
    if args.get("account_id"):
        account_id = args["account_id"]
        records = [r for r in records if account_id in (r.data.get("source_account_id"), r.data.get("destination_account_id"), r.data.get("account_id"))]
    for query_field, comparison in (("start", lambda a, b: a >= b), ("end", lambda a, b: a <= b)):
        when = args.get(query_field) or args.get(query_field + "_date")
        if when:
            date_string(when)
            records = [r for r in records if comparison(r.data.get("date", ""), when)]
    return records


@bp.get("/<resource>")
@login_required
def collection(resource):
    kind = kind_for(resource)
    if kind == "currency":
        items = currency_definitions()
        return jsonify(items=items, total=len(items), page=1, page_size=len(items))
    records = filtered_records(kind, request.args)
    extra = {}
    if kind in ('transaction', 'subscription'):
        from .table_totals import table_summary
        extra['summary'] = table_summary([r.data for r in records], request.args, monthly=kind == 'subscription')
    if kind == "transaction":
        records.sort(key=lambda r: (r.data.get("date", ""), r.last_modified), reverse=True)
    elif kind in ("account", "category", "tag", "subscription", "rule", "scenario", "wish"):
        records.sort(key=lambda r: r.data.get("name", "").casefold())
    if request.args.get('sort_by'):
        records = sort_records(records, kind, request.args['sort_by'], request.args.get('sort_direction', 'asc'))
    try:
        page, size = int(request.args.get("page", 1)), int(request.args.get("page_size", 50))
        if page < 1 or not 1 <= size <= 500:
            raise ValueError()
    except ValueError:
        raise ApiError("page must be positive and page_size between 1 and 500")
    return jsonify(items=[public_record(r) for r in records[(page - 1) * size:page * size]], total=len(records), page=page, page_size=size, **extra)


@bp.get("/<resource>/<record_id>")
@login_required
def detail(resource, record_id):
    return jsonify(public_record(get_record(kind_for(resource), record_id)))


@bp.get("/accounts/<account_id>/balance-history")
@login_required
def account_history(account_id):
    account = get_record("account", account_id)
    if "transaction_ids" in request.args:
        ids = set(request.args["transaction_ids"].split(","))
        if "" in ids or len(ids) > 500 or "start" in request.args or "end" in request.args:
            raise ApiError("Provide up to 500 transaction IDs without a date range")
        return jsonify(balance_history(account, transaction_ids=ids))
    start = date_string(request.args.get("start"), "start")
    end = date_string(request.args.get("end"), "end")
    if start > end:
        raise ApiError("Start date must be on or before end date")
    return jsonify(balance_history(account, start=start, end=end))


@bp.post("/<resource>")
@login_required
def create(resource):
    if resource == "currencies" and g.user.role != "admin":
        raise ApiError("Administrator access is required", 403, "forbidden")
    record = save_record(kind_for(resource), body(), g.user)
    db.session.commit()
    return jsonify(public_record(record)), 201


@bp.patch("/<resource>/<record_id>")
@login_required
def update(resource, record_id):
    if resource == "currencies" and g.user.role != "admin":
        raise ApiError("Administrator access is required", 403, "forbidden")
    data = body()
    get_record(kind_for(resource), record_id)
    record = save_record(kind_for(resource), data, g.user, record_id=record_id, expected_revision=data.get("revision"))
    db.session.commit()
    return jsonify(public_record(record))


@bp.delete("/<resource>/<record_id>")
@login_required
def remove(resource, record_id):
    if resource == "currencies" and g.user.role != "admin":
        raise ApiError("Administrator access is required", 403, "forbidden")
    data = request.get_json(silent=True) or {}
    record = void_record(kind_for(resource), record_id, g.user, data.get("revision"))
    db.session.commit()
    return jsonify(record.to_dict())


@bp.post("/accounts/<account_id>/reconcile")
@login_required
def reconcile(account_id):
    data = body()
    journal = reconcile_account(account_id, data.get("balance"), data.get("date"), g.user, data.get("revision"))
    db.session.commit()
    return jsonify(account=public_record(get_record("account", account_id)), adjustment=journal.to_dict())


@bp.get("/subscriptions/<subscription_id>/occurrences")
@login_required
def subscription_occurrences(subscription_id):
    subscription = get_record("subscription", subscription_id)
    start = date.fromisoformat(date_string(request.args.get("start", date.today().isoformat())))
    end = date.fromisoformat(date_string(request.args.get("end", f"{start.year}-12-31")))
    used = {r.data.get("subscription_date"): r.id for r in list_records("transaction") if r.data.get("subscription_id") == subscription_id}
    return jsonify(items=[{"date": when.isoformat(), "transaction_id": used.get(when.isoformat()), "fulfilled": when.isoformat() in used} for when in occurrences(subscription.data, start, end)])


@bp.post("/rules/<rule_id>/preview")
@login_required
def preview_rule(rule_id):
    rule = get_record("rule", rule_id)
    data = body()
    transaction = data.get("transaction", {})
    if not isinstance(transaction, dict):
        raise ApiError("transaction must be an object")
    return jsonify(before=transaction, after=apply_transaction_rules(transaction, [rule]))


@bp.post('/rules/apply-drafts')
@login_required
def apply_draft_rules():
    from .statement_import import FIELDS
    rows = body().get('transactions')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000 or any(not isinstance(row, dict) for row in rows):
        raise ApiError('Provide between 1 and 1000 transaction drafts.')
    for row in rows:
        if set(row) - set(FIELDS):
            raise ApiError('Invalid transaction draft fields.')
        for field, value in row.items():
            valid = (type(value) is bool if field in ('is_refund', 'investment_fee') else
                     isinstance(value, list) and all(isinstance(tag, str) for tag in value) if field == 'tag_ids' else
                     isinstance(value, str) or (field in ('category_id', 'budget_id', 'subscription_id', 'subscription_date') and value is None))
            if not valid:
                raise ApiError(f'Invalid {field} in draft.')
    rules = list_records('rule')
    transactions = []
    for row in rows:
        updated = apply_transaction_rules(row, rules)
        try:
            _link_subscription(updated, None)
        except (ApiError, ValueError, KeyError):
            # Drafts can be incomplete or have an unavailable explicit occurrence.
            # Keep rule changes so the user can finish reviewing them.
            pass
        transactions.append({key: value for key, value in updated.items() if key in FIELDS})
    return jsonify(transactions=transactions)


@bp.post('/rules/run')
@login_required
def run_rules():
    data = body()
    ids = data.get('rule_ids')
    accounts = data.get('account_ids', [])
    if not isinstance(ids, list) or not ids or any(not isinstance(value, str) for value in ids):
        raise ApiError('Choose at least one rule.')
    if not isinstance(accounts, list) or any(not isinstance(value, str) for value in accounts):
        raise ApiError('account_ids must be a list of account identifiers.')
    rules = [get_record('rule', identity) for identity in dict.fromkeys(ids)]
    for identity in accounts:
        get_record('account', identity)
    start = date_string(data['start']) if data.get('start') else None
    end = date_string(data['end']) if data.get('end') else None
    if start and end and start > end:
        raise ApiError('Start date must be on or before end date.')
    changed = 0
    for record in list_records('transaction'):
        tx = record.data
        if tx.get('system') or (start and tx['date'] < start) or (end and tx['date'] > end):
            continue
        if accounts and not set(accounts).intersection((tx.get('source_account_id'), tx.get('destination_account_id'))):
            continue
        updated = apply_transaction_rules(tx, rules)
        before = {key: value for key, value in tx.items() if key != 'applied_rule_ids'}
        after = {key: value for key, value in updated.items() if key != 'applied_rule_ids'}
        if before != after:
            save_record('transaction', updated, g.user, record.id, record.revision, 'rule', False)
            changed += 1
    db.session.commit()
    return jsonify(total=changed)


@bp.post("/rules/<rule_id>/reapply")
@login_required
def reapply_rule(rule_id):
    rule = get_record("rule", rule_id)
    ids = body().get("transaction_ids", [])
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500:
        raise ApiError("Choose between 1 and 500 transaction_ids")
    changed = []
    for record_id in dict.fromkeys(ids):
        record = get_record("transaction", record_id)
        if record.data.get("system"):
            continue
        data = apply_transaction_rules(record.data, [rule])
        if data.get("applied_rule_ids"):
            changed.append(save_record("transaction", data, g.user, record.id, record.revision, "rule", False).to_dict())
    db.session.commit()
    return jsonify(items=changed, total=len(changed))


@bp.get('/transactions/bulk-edit/preview')
@login_required
def preview_bulk_edit():
    records = [r for r in filtered_records('transaction', request.args) if not r.data.get('system')]
    return jsonify(targets=[dict(id=r.id, revision=r.revision) for r in records], total=len(records))


@bp.post('/transactions/bulk-edit')
@login_required
def bulk_edit_transactions():
    from .statement_import import FIELDS
    data = body()
    field, value, targets = data.get('field'), data.get('value'), data.get('targets')
    if not isinstance(field, str) or field not in FIELDS or 'value' not in data:
        raise ApiError('Choose a transaction field and value.')
    valid = (type(value) is bool if field in ('is_refund', 'investment_fee') else
             isinstance(value, list) and all(isinstance(tag, str) for tag in value) if field == 'tag_ids' else
             isinstance(value, str) or (field in ('category_id', 'budget_id', 'subscription_id', 'subscription_date') and value is None))
    if not valid:
        raise ApiError(f'Invalid {field} value.')
    if not isinstance(targets, list) or not targets or any(
            not isinstance(t, dict) or not isinstance(t.get('id'), str) or
            type(t.get('revision')) is not int or t['revision'] < 1 for t in targets):
        raise ApiError('Provide transaction identifiers and revisions.')
    if len({t['id'] for t in targets}) != len(targets):
        raise ApiError('Transaction identifiers must be unique.')
    records = [(get_record('transaction', t['id']), t['revision']) for t in targets]
    for record, revision in records:
        if record.data.get('system'):
            raise ApiError('System journals cannot be bulk edited.')
        if record.revision != revision:
            raise ApiError('A transaction changed since this preview. Close and reopen the bulk editor.', 409, 'revision_conflict')
    for record, revision in records:
        patch = {field: value}
        if field == 'type' and value != 'Expense':
            patch.update(is_refund=False, investment_fee=False)
        if field == 'subscription_id':
            patch['subscription_date'] = None
        save_record('transaction', patch, g.user, record.id, revision, apply_rules=False)
    db.session.commit()
    return jsonify(total=len(records))


@bp.post('/wishlists/estimate')
@login_required
def estimate_wish():
    from .wishlists import validate_schedule, savings_plan
    data = body()
    validate_schedule(data)
    return jsonify(savings_plan(data))


@bp.get('/wishlist-summary')
@login_required
def wishlist_summary():
    from .analytics import today
    from .wishlists import wish_summary
    as_of = date.fromisoformat(date_string(request.args.get('as_of', today().isoformat()), 'as_of'))
    transfers = [r for r in list_records('transaction') if r.data.get('type') == 'Transfer']
    items = [wish_summary(r, transfers, as_of) for r in list_records('wish')]
    return jsonify(items=items, as_of=as_of.isoformat())
