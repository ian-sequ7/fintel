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
    name: str
    ticker: str | None  # None: no accepted match (a coverage gap, not a non-company)
    ticker_source: str | None
    match_confidence: float
    first_price_date: dt.date | None
    last_price_date: dt.date | None
    delisted: bool


def _date(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def large_universe(year: int, data_dir: Path = config.DATA_DIR) -> list[Entry]:
    """Companies whose public float dated in calendar `year` reached the build threshold.

    The float is only published after its date, so a decision made during year Y
    should use large_universe(Y - 1) to avoid look-ahead.
    """
    path = data_dir / "universe.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} missing: run scripts/universe_history_build.py")
    if year not in config.YEARS:
        raise ValueError(f"year {year} outside {config.YEARS.start}-{config.YEARS.stop - 1}")
    built = json.loads(path.read_text())
    return [
        Entry(e["cik"], e["name"], e["ticker"], e["ticker_source"], e["match_confidence"],
              _date(e["first_price_date"]), _date(e["last_price_date"]), e["delisted"])
        for e in built["entries"]
        if e["floats"].get(str(year), 0) >= built["threshold"]
    ]


def load_prices(entry: Entry, data_dir: Path = config.DATA_DIR) -> list[tuple[dt.date, float]]:
    """(date, adjClose) oldest first; empty if not fetched or the series failed validation."""
    if not entry.ticker:
        return []
    path = price_path(data_dir, entry.ticker, entry.first_price_date.isoformat())
    if not path.exists():
        return []
    cached = json.loads(path.read_text())
    if cached["status"] != "ok":
        return []
    return [(dt.date.fromisoformat(r["date"][:10]), float(r["adjClose"]))
            for r in cached["rows"] if r.get("adjClose") is not None]
