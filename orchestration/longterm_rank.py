"""
Fetch inputs for the long-term rank (domain/longterm_rank.py) and rank a set of tickers.

Fundamentals: SEC 10-K facts (adapters.sec_facts.get_annual_metrics).
Market inputs (FCF yield, forward P/E, 10y max drawdown, splits): Yahoo via yfinance (REPORTED).
Foreign filers (no us-gaap facts, e.g. ASML) get market metrics only; their fundamentals stay
missing (neutral 0.5) and the row is labelled UNVERIFIED.

Never raises for one ticker: a failed source leaves its metrics missing.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta

from adapters.sec_facts import get_annual_metrics
from domain.longterm_rank import rank_order, score_set

log = logging.getLogger(__name__)


def _fcf_yield_pct(quarterly_fcf, market_cap: float) -> float | None:
    """TTM FCF / market cap in %. None unless 4 valid quarters exist: a partial
    sum would understate TTM FCF and skew the rank."""
    fcf = quarterly_fcf.dropna().sort_index().tail(4)
    if len(fcf) < 4:
        return None
    return round(100 * float(fcf.sum()) / market_cap, 2)


def _maxdd_10y(prices: list[tuple[datetime, float]]) -> float | None:
    """Worst peak-to-trough % over the last 10 years of (date, close)."""
    if not prices:
        return None
    cutoff = prices[-1][0] - timedelta(days=int(365.25 * 10))
    closes = [v for d, v in prices if d >= cutoff]
    if len(closes) < 2:
        return None
    peak, worst = closes[0], 0.0
    for v in closes:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return round(100 * worst, 1)


def _yahoo_market(ticker: str) -> tuple[dict[str, float | None], list[tuple[str, float]], list[str]]:
    """({fcf_yield_%, fwd_pe, maxdd_10y_%}, splits [(ISO date, ratio)], failed sections).

    Every call goes through the screen's paced, counted _yahoo_call (circuit breaker and stage-2
    deadline respected); the drawdown reuses the batched 11y history when present."""
    import yfinance as yf

    from orchestration.policy_screen import _HISTORY, _yahoo_call

    y = yf.Ticker(ticker)
    out: dict[str, float | None] = {"fcf_yield_%": None, "fwd_pe": None, "maxdd_10y_%": None}
    splits: list[tuple[str, float]] = []
    failed: list[str] = []
    try:
        info = _yahoo_call("rank info", lambda: y.info or {})
        mc = info.get("marketCap")
        fpe = info.get("forwardPE")
        if isinstance(fpe, (int, float)) and not math.isnan(fpe):
            out["fwd_pe"] = round(fpe, 1)
        q = _yahoo_call("rank cashflow", lambda: y.quarterly_cashflow)
        if mc and q is not None and "Free Cash Flow" in q.index:
            out["fcf_yield_%"] = _fcf_yield_pct(q.loc["Free Cash Flow"], mc)
    except Exception as e:
        log.info("%s Yahoo fundamentals unavailable: %s", ticker, e)
        failed.append("valuation")
    hist = _HISTORY.get(ticker)
    if hist:
        out["maxdd_10y_%"] = _maxdd_10y(hist)
    else:
        try:
            h = _yahoo_call("rank history", lambda: y.history(period="10y", auto_adjust=True)["Close"].dropna())
            out["maxdd_10y_%"] = round(100 * float((h / h.cummax() - 1).min()), 1)
        except Exception as e:
            log.info("%s Yahoo history unavailable: %s", ticker, e)
            failed.append("drawdown")
    try:
        splits = [(ts.strftime("%Y-%m-%d"), float(r)) for ts, r in _yahoo_call("rank splits", lambda: y.splits).items()]
    except Exception as e:
        log.info("%s splits unavailable: %s", ticker, e)
        failed.append("splits")
    return out, splits, failed


def fetch_rank_metrics(ticker: str) -> dict:
    """{metrics: {name: value|None}, source, notes}."""
    market, splits, failed = _yahoo_market(ticker)
    try:
        sec, notes, source = get_annual_metrics(ticker, splits)
    except Exception as e:  # SEC outage must not break the screen
        sec, notes, source = {}, [], f"UNVERIFIED: {type(e).__name__}"
    if failed:
        # Missing inputs score as neutral; say so instead of ranking silently on SEC-only data.
        notes = [f"market inputs unavailable ({', '.join(failed)}): scored as neutral", *notes]
    return {"metrics": {**sec, **market}, "source": source, "notes": notes}


def rank_tickers(tickers: list[str]) -> dict[str, dict]:
    """ticker -> {rank, rankScore, rankMetrics, rankSource, rankNotes}, ranked within this set."""
    fetched = {t: fetch_rank_metrics(t) for t in tickers}
    scores = score_set({t: f["metrics"] for t, f in fetched.items()})
    ranks = rank_order(scores)
    return {
        t: {
            "rank": ranks[t],
            "rankScore": scores[t],
            "rankMetrics": fetched[t]["metrics"],
            "rankSource": fetched[t]["source"],
            "rankNotes": fetched[t]["notes"],
        }
        for t in tickers
    }


def attach_ranks(rows: list[dict]) -> None:
    """Rank the PASS rows against each other and add the fields in place.
    Never changes a verdict. Non-PASS rows are not ranked."""
    passed = [r["ticker"] for r in rows if r.get("verdict") == "PASS"]
    if not passed:
        return
    try:
        info = rank_tickers(passed)
    except Exception as e:
        log.warning("long-term rank failed: %s", e)
        return
    for r in rows:
        if r["ticker"] in info:
            r.update(info[r["ticker"]])
