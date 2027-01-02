"""Read side used by the backtest: the built universe and its cached prices."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path

from . import config
from .prices import price_path


@dataclass(frozen=True)
class Entry:
    cik: int
    name: str  # newest filed name: future information, for display only
    ticker: str | None  # None: no accepted match (a coverage gap, not a non-company)
    ticker_source: str | None
    match_confidence: float
    first_price_date: dt.date | None
    last_price_date: dt.date | None
    delisted: bool


def _date(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def _known_float(facts: list[dict], cutoff: dt.date) -> float | None:
    """The newest float that had been filed by `cutoff` and is not stale."""
    oldest = (cutoff - dt.timedelta(days=config.FACT_MAX_AGE_DAYS)).isoformat()
    known = [
        f
        for f in facts
        if f["filed"] and f["filed"] <= cutoff.isoformat() and oldest <= f["end"]
    ]
    return max(known, key=lambda f: f["end"])["val"] if known else None


def large_universe(
    year: int, cutoff: dt.date | None = None, data_dir: Path = config.DATA_DIR
) -> list[Entry]:
    """Companies that were large as known at `cutoff` (default: 31 December of year - 1).

    This is the universe for decisions made during `year`. Only floats filed on or before
    the cutoff count. name, delisted, last_price_date and the ticker match itself use later
    information: they locate price data and must never be inputs to a decision.
    """
    path = data_dir / "universe.json"
    if not path.exists():
        raise FileNotFoundError(
            f"{path} missing: run scripts/universe_history_build.py"
        )
    first, last = config.YEARS.start + 1, config.YEARS.stop + 1
    if not first <= year <= last:
        raise ValueError(f"year {year} outside {first}-{last}")
    cutoff = cutoff or dt.date(year - 1, 12, 31)
    built = json.loads(path.read_text())
    return [
        Entry(
            e["cik"],
            e["name"],
            e["ticker"],
            e["ticker_source"],
            e["match_confidence"],
            _date(e["first_price_date"]),
            _date(e["last_price_date"]),
            e["delisted"],
        )
        for e in built["entries"]
        if (_known_float(e["facts"], cutoff) or 0) >= built["threshold"]
    ]


def price_source(entry: Entry, data_dir: Path = config.DATA_DIR) -> str | None:
    """ "yahoo" or "tiingo": where load_prices reads this entry from; None without a series.

    Delisted companies are read from Tiingo, living ones from Yahoo. A living company with no
    usable Yahoo cache falls back to a Tiingo one.
    """
    if not entry.ticker:
        return None
    path = price_path(data_dir, entry.ticker, entry.first_price_date.isoformat())
    if not path.exists() or json.loads(path.read_text())["status"] != "ok":
        return None
    return "yahoo" if path.parent.name == "prices_yahoo" else "tiingo"


def load_prices(
    entry: Entry, data_dir: Path = config.DATA_DIR
) -> list[tuple[dt.date, float]]:
    """(date, adjClose) oldest first; empty if not fetched or the series failed validation."""
    if not entry.ticker:
        return []
    path = price_path(data_dir, entry.ticker, entry.first_price_date.isoformat())
    if not path.exists():
        return []
    cached = json.loads(path.read_text())
    if cached["status"] != "ok":
        return []
    cut = config.history_start(entry.ticker, entry.last_price_date.isoformat())
    return [
        (dt.date.fromisoformat(r["date"][:10]), float(r["adjClose"]))
        for r in cached["rows"]
        if r.get("adjClose") is not None and (not cut or r["date"][:10] >= cut)
    ]
