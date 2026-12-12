"""Exact-decimal totals for filtered tables, independent of pagination."""
from decimal import Decimal

from .analytics import today
from .ledger import list_records, rate_for
from .validation import ApiError


def reporting_currency():
    from .admin import private_settings
    return private_settings()['default_currency']


def table_summary(rows, filters=None, monthly=False):
    filters = filters or {}
    currency = reporting_currency()
    as_of = today().isoformat()
    accounts = {r.id: r.data for r in list_records('account', include_deleted=True)}
    rates = {}
    warnings = []
    total = Decimal(0)

    def rate(code, when):
        key = (code, when)
        if key not in rates:
            rates[key] = rate_for(code, when)
        return rates[key]

    def selected(identity):
        account = accounts.get(identity, {})
        return (account.get('account_class') in ('asset', 'liability')
                and (not filters.get('account_id') or identity == filters['account_id'])
                and (not filters.get('account_type') or account.get('type') == filters['account_type']))

    for row in rows:
        if monthly and (not row.get('active', True) or row['start_date'] > as_of
                        or (row.get('end_date') and row['end_date'] < as_of)):
            continue
        when = as_of if monthly else row['date']
        direction = -1 if row.get('type', 'Expense') == 'Expense' and not row.get('is_refund') else 1
        incoming = False
        if row.get('type') == 'Transfer':
            outgoing = selected(row.get('source_account_id'))
            incoming = selected(row.get('destination_account_id'))
            if outgoing == incoming:
                continue
            direction = 1 if incoming else -1
        try:
            if monthly:
                native = Decimal(row['amount'])
                code = row.get('currency') or accounts.get(row.get('source_account_id'), {}).get('currency', 'USD')
                usd = native * rate(code, when) if native else Decimal(0)
                # Divide once after conversion to avoid rounding intermediate estimates.
                numerator, denominator = {
                    'daily': (365, 12), 'weekly': (52, 12),
                    'monthly': (1, 1), 'yearly': (1, 12),
                }[row.get('frequency', 'monthly')]
                amount = usd * numerator
                divisor = Decimal(denominator * int(row.get('interval', 1)))
            else:
                key = 'destination_usd_amount' if incoming else 'usd_amount'
                saved = row.get(key)
                if saved is not None:
                    amount = Decimal(saved)
                else:
                    prefix = 'destination_' if incoming else ''
                    native = Decimal(row.get(prefix + 'amount', row['amount']))
                    code = row.get(prefix + 'currency') or row.get('currency', 'USD')
                    snapshot = row.get(prefix + 'fx_rate')
                    amount = native * (Decimal(snapshot) if snapshot is not None else rate(code, when))
                divisor = Decimal(1)
            if amount:
                total += direction * amount / (divisor * rate(currency, when))
        except ApiError as exc:
            if exc.code != 'missing_rate':
                raise
            message = str(exc)
            if message not in warnings:
                warnings.append(message)
    return dict(amount=None if warnings else format(total, 'f'), currency=currency,
                basis='monthly' if monthly else 'transactions', incomplete=bool(warnings), warnings=warnings)
