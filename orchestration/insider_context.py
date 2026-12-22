"""
Attach insider-trading context to policy-screen rows (context only, never a verdict input).

Finnhub's free tier allows 60 calls/min, so only PASS and INCOMPLETE rows are fetched and
calls are paced. A failure for one ticker nulls its numbers; it never raises.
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

SOURCE = "Finnhub (SEC Form 4 transactions)"
CONTEXT_VERDICTS = ("PASS", "INCOMPLETE")
_PACE_SECONDS = 1.1  # 60 calls/min free tier, with headroom
_NULLS = {"insiderBuys90d": None, "insiderBuyValue90d": None, "insiderSellsS90d": None}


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
    fetch: Callable[[str, int], list[dict]] = _finnhub_fetch,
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
    fetch: Callable[[str, int], list[dict]] = _finnhub_fetch,
    as_of: date | None = None,
    pace: float = _PACE_SECONDS,
) -> None:
    """Add row["context"] in place for PASS and INCOMPLETE rows. Never changes a verdict."""
    as_of = as_of or date.today()
    todo = [r for r in rows if r.get("verdict") in CONTEXT_VERDICTS]
    for i, r in enumerate(todo):
        if i and pace:
            time.sleep(pace)
        r["context"] = build_context(r["ticker"], as_of, fetch)
