"""Standard same-day ordering for running balances.

Within one day, credits (amount >= 0) are applied before debits, then rows
fall back to id order. This means same-day ordering never creates an artificial
dip: each day's lowest point is its opening or closing balance. Every running
balance, minimum balance and "latest row" lookup must use this order so pages
agree with each other.
"""
from sqlalchemy import case


def ledger_order(date_column, amount_column, id_column, descending=False):
    """Return ``order_by`` clauses for chronological ledger order."""
    is_debit = case((amount_column < 0, 1), else_=0)
    if descending:
        return (date_column.desc(), is_debit.desc(), id_column.desc())
    return (date_column.asc(), is_debit.asc(), id_column.asc())


def ledger_sort_key(txn_date, amount, txn_id):
    """Python sort key matching ``ledger_order`` (ascending)."""
    return (txn_date, 1 if amount < 0 else 0, txn_id)
