"""Yahoo daily prices for companies that are still listed, cached in Tiingo's row format.

Yahoo's Close is split-adjusted. Rows store it as traded (times every later split) with a
splitFactor, so readers treat both sources the same way.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

from . import config, prices
from .files import write_atomic


def yahoo_path(data_dir: Path, symbol: str, start: str) -> Path:
    return data_dir / "prices_yahoo" / f"{symbol}_{start}.json"


def _history(symbol: str, start: str):
    import yfinance as yf  # imported here so the read side does not need it

    return yf.Ticker(symbol).history(
        start=start, auto_adjust=False, actions=True, raise_errors=True
    )


def to_rows(frame, start: str) -> list[dict]:
    """yfinance history -> Tiingo-shaped rows from `start` on."""
    rows, later = [], 1.0
    records = list(frame.iterrows())
    for day, r in reversed(records):
        split = float(r.get("Stock Splits") or 0.0) or 1.0
        close, adj = float(r["Close"]), float(r["Adj Close"])
        if close == close and adj == adj:  # skip NaN days
            rows.append(
                {
                    "date": day.strftime("%Y-%m-%d"),
                    "close": close * later,
                    "adjClose": adj,
                    "splitFactor": split,
                }
            )
        later *= split
    return [r for r in reversed(rows) if r["date"] >= start]


def living(universe: dict) -> list[prices.Target]:
    """Accepted targets of companies that are still listed."""
    alive = {"entries": [e for e in universe["entries"] if not e["delisted"]]}
    return prices.targets(alive)


def fetch(
    wanted: list[prices.Target],
    data_dir: Path = config.DATA_DIR,
    refresh: bool = False,
    history: Callable = _history,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> list[str]:
    """Download what is not cached. Returns the symbols that failed."""
    failed = []
    for target in wanted:
        symbol, start, end, _, last_year = target
        path = yahoo_path(data_dir, symbol, start)
        if path.exists() and not refresh:
            continue
        # `start` is the listing's first price date: nothing from before it is borrowed
        cut, first_year = prices.clipped(target)
        since = max(cut, config.YAHOO_START)
        try:
            rows = to_rows(history(symbol, since), since)
        except Exception as e:  # yfinance raises many unrelated types
            failed.append(symbol)
            log(f"{symbol}: {type(e).__name__}")
            sleep(config.YAHOO_PAUSE)
            continue
        status = prices._status(
            rows, since, end, max(first_year, int(since[:4])), last_year
        )
        write_atomic(
            path, json.dumps({"source": "yahoo", "status": status, "rows": rows})
        )
        log(f"{symbol} from {since}: {status}, {len(rows)} rows")
        sleep(config.YAHOO_PAUSE)
    return failed


def prune(data_dir: Path, records: list[dict]) -> int:
    """Remove Yahoo caches of companies that are no longer living entries, so that a
    delisted company is only ever read from Tiingo."""
    keep = {
        yahoo_path(data_dir, e["ticker"], e["first_price_date"]).name
        for e in records
        if e["ticker"] and not e["delisted"]
    }
    stale = [
        p for p in (data_dir / "prices_yahoo").glob("*.json") if p.name not in keep
    ]
    for path in stale:
        path.unlink()
    return len(stale)
