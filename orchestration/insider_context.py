"""
Attach insider-trading context to policy-screen rows (context only, never a verdict input).

Form 4 filings come straight from SEC EDGAR (adapters/sec_form4.py, paced by sec_facts), so no
API key is needed. Only PASS and INCOMPLETE rows are fetched. A failure for one ticker nulls its
numbers; it never raises. `_finnhub_fetch` stays as an injectable fallback (needs a key).
13F fund counts are intentionally not attached: the existing 13F adapter maps CUSIP to
ticker for ~47 hard-coded names only, so a zero would be indistinguishable from "unmapped".
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date

from domain.insider_context import insider_summary

log = logging.getLogger(__name__)

SOURCE = "SEC Form 4"
CONTEXT_VERDICTS = ("PASS", "INCOMPLETE")
MAX_CONSECUTIVE_FAILURES = 4
_PACE_SECONDS = 0.0  # SEC pacing is enforced per request inside adapters/sec_facts.py
_NULLS = {"insiderBuys90d": None, "insiderBuyValue90d": None, "insiderSellsS90d": None}


def _sec_fetch(ticker: str, days: int) -> list[dict]:
    from adapters import sec_facts, sec_form4

    cik = sec_facts.ticker_to_cik(ticker)
    if cik is None:
        raise sec_facts.SecError(f"{ticker} not in SEC ticker list")
    return sec_form4.fetch_form4(cik, date.today(), days)


def _finnhub_fetch(ticker: str, days: int) -> list[dict]:
    from adapters.finnhub import FinnhubAdapter

    adapter = FinnhubAdapter()
    if not adapter.is_configured():
        raise RuntimeError("Finnhub key not set")
    obs = adapter.get_insider_transactions(ticker, days=days, store_in_db=False)
    return [o.data for o in obs]


def build_context(
    ticker: str,
    as_of: date,
    fetch: Callable[[str, int], list[dict]] = _sec_fetch,
    days: int = 90,
) -> dict:
    ctx: dict = {"source": SOURCE, "asOf": as_of.isoformat()}
    try:
        ctx |= insider_summary(fetch(ticker, days), as_of, days)
    except Exception as e:
        log.info("insider context unavailable for %s: %s", ticker, e)
        ctx |= _NULLS | {"error": f"{type(e).__name__}: {e}"[:120]}
    return ctx


def attach_context(
    rows: list[dict],
    fetch: Callable[[str, int], list[dict]] = _sec_fetch,
    as_of: date | None = None,
    pace: float = _PACE_SECONDS,
) -> None:
    """Add row["context"] in place for PASS and INCOMPLETE rows. Never changes a verdict."""
    as_of = as_of or date.today()
    todo = [r for r in rows if r.get("verdict") in CONTEXT_VERDICTS]
    failures = 0
    for i, r in enumerate(todo):
        if failures >= MAX_CONSECUTIVE_FAILURES:  # SEC down: don't burn 4 retries x 40s per row
            r["context"] = {"source": SOURCE, "asOf": as_of.isoformat()} | _NULLS | {"error": "skipped: SEC unavailable"}
            continue
        if i and pace:
            time.sleep(pace)
        r["context"] = build_context(r["ticker"], as_of, fetch)
        failures = failures + 1 if "error" in r["context"] else 0
