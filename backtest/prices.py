"""
Yahoo prices for survivors, cached under data/local/backtest/ (gitignored; never commit).

One download (auto_adjust=False) gives both series: "Close" (split-adjusted only, for market cap)
and "Adj Close" (split- and dividend-adjusted, the same total-return series auto_adjust=True gives).
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "local" / "backtest"
FIELDS = {"close": "Close", "adj": "Adj Close", "splits": "Stock Splits"}
START = "2000-01-01"
MAX_BATCHES = 10


def _read(cache: Path) -> dict[str, pd.DataFrame]:
    if not all((cache / f"{f}.csv").exists() for f in FIELDS):
        return {f: pd.DataFrame() for f in FIELDS}
    return {f: pd.read_csv(cache / f"{f}.csv", index_col=0, parse_dates=True) for f in FIELDS}


def load(tickers: list[str], cache: Path = CACHE_DIR) -> dict[str, pd.DataFrame]:
    """{"close"|"adj"|"splits": date x ticker}. Downloads only tickers not cached yet."""
    have = _read(cache)
    need = sorted(set(tickers) - set(have["adj"].columns))
    if need:
        import yfinance as yf

        size = math.ceil(len(need) / MAX_BATCHES)
        parts = []
        for i in range(0, len(need), size):
            batch = need[i : i + size]
            data = yf.download(
                batch, start=START, auto_adjust=False, actions=True, progress=False, threads=4, group_by="column"
            )
            if data.empty:
                raise RuntimeError(f"Yahoo returned nothing for a batch of {len(batch)} tickers (network blocked?)")
            parts.append({f: data[col] for f, col in FIELDS.items()})
        for f in FIELDS:
            new = pd.concat([p[f] for p in parts], axis=1)
            if f != "splits":
                new = new.dropna(axis=1, how="all")  # a failed ticker is retried next run
            new.index = pd.DatetimeIndex(new.index).tz_localize(None)
            have[f] = pd.concat([have[f], new], axis=1).sort_index()
        have["splits"] = have["splits"].reindex(columns=have["adj"].columns).fillna(0.0)
        cache.mkdir(parents=True, exist_ok=True)
        for f in FIELDS:
            have[f].to_csv(cache / f"{f}.csv")
    return have
