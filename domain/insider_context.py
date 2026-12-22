"""
Insider-trading context for the policy screen. Pure functions.

CONTEXT ONLY: these numbers are shown next to a row and never enter a verdict or the
long-term rank (IPS rule 12).

Finnhub passes through SEC Form 4 transaction codes. Only code P (open-market purchase)
is a buy in the sense that matters here. F (tax withholding), M (option exercise),
A (grant/award), G (gift) and the rest are routine and ignored. S (open-market sale)
is counted separately.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

BUY_CODE = "P"
SELL_CODE = "S"


def _txn_date(raw: object) -> date | None:
    try:
        return datetime.strptime(str(raw), "%Y-%m-%d").date()
    except ValueError:
        return None


def insider_summary(txns: list[dict], as_of: date, days: int = 90) -> dict:
    """Counts of open-market buys (P) and sells (S) dated within `days` before `as_of`.

    `txns`: dicts with transaction_code, shares_change (absolute), transaction_price
    (may be missing) and transaction_date (YYYY-MM-DD). Undated rows are ignored.
    insiderBuyValue90d sums shares x price over the buys that have a price (None when
    there are buys but none has a price; 0.0 when there are no buys).
    """
    start = as_of - timedelta(days=days)
    buys: list[dict] = []
    sells = 0
    for t in txns:
        d = _txn_date(t.get("transaction_date"))
        if d is None or not start <= d <= as_of:
            continue
        code = str(t.get("transaction_code") or "").strip().upper()
        if code == BUY_CODE:
            buys.append(t)
        elif code == SELL_CODE:
            sells += 1
    priced = [
        abs(t.get("shares_change") or 0) * t["transaction_price"]
        for t in buys
        if (t.get("transaction_price") or 0) > 0
    ]
    value = round(sum(priced), 2) if priced else (0.0 if not buys else None)
    return {
        "insiderBuys90d": len(buys),
        "insiderBuyValue90d": value,
        "insiderSellsS90d": sells,
    }
