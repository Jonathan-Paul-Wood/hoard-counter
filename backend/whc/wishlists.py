"""Savings plans and transfer-funded balances; schedules never create money."""
from datetime import date
from decimal import Decimal, ROUND_CEILING

from .budgets import credit_count
from .validation import ApiError, amount, date_string, decimal, money


def validate_schedule(data):
    data['amount'] = amount(data.get('amount'), 'USD', 'amount', positive=True)
    data['start_date'] = date_string(data.get('start_date'), 'start_date')
    data['end_date'] = date_string(data.get('end_date'), 'end_date')
    if data['end_date'] < data['start_date']:
        raise ApiError('Target date must be on or after the start date.')
    if data.get('period') not in ('day', 'week', 'month', 'year'):
        raise ApiError('Period must be day, week, month, or year.')
    if type(data.get('frequency')) is not int or data['frequency'] < 1:
        raise ApiError('Repeat every must be a positive integer.')


def savings_plan(data):
    count = credit_count(data, date.fromisoformat(data['end_date']))
    # Round up so following the plan always reaches the target to the cent.
    per_period = (decimal(data['amount']) / count).quantize(Decimal('.01'), rounding=ROUND_CEILING)
    return dict(planned_deposits=count, per_period=money(per_period))


def wish_summary(record, transfers, as_of):
    data = record.data
    plan = savings_plan(data)
    saved = sum((decimal(tx.data['usd_amount']) * (-1 if tx.data.get('wish_direction') == 'remove' else 1)
                 for tx in transfers if tx.data.get('wish_id') == record.id and tx.data['date'] <= as_of.isoformat()), Decimal(0))
    target = decimal(data['amount'])
    due = credit_count(data, as_of)
    expected = min(target, decimal(plan['per_period']) * due)
    status = ('fulfilled' if data.get('fulfilled') else 'archived' if data.get('archived') else
              'funded' if saved >= target else 'upcoming' if as_of.isoformat() < data['start_date'] else
              'behind' if saved < expected else 'on_track')
    return dict(**record.to_dict(), **plan, saved=money(saved), remaining=money(max(Decimal(0), target - saved)),
                expected_saved=money(expected.quantize(Decimal('.01'))),
                progress=money(saved / target * 100), status=status, deposits_due=due)
