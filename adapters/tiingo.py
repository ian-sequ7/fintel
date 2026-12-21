"""
Tiingo end-of-day prices (second source for D2 history / D3 drawdown).

- Key from FINTEL_TIINGO_KEY, sent in the Authorization header (never in URLs or logs).
- Free plan is small (~50 requests/hour, ~500 unique symbols/month), so results
  are cached on disk for 7 days and callers should only cross-check a short list.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache" / "tiingo"
URL = "https://api.tiingo.com/tiingo/daily/{ticker}/prices?startDate={start}&resampleFreq=daily"


class TiingoError(Exception):
    pass


def available() -> bool:
    return bool(os.environ.get("FINTEL_TIINGO_KEY"))


def daily_adjusted(
    ticker: str, start: str = "1990-01-01", max_age_days: float = 7
) -> list[tuple[dt.datetime, float]]:
    """(date, adjClose) oldest first. Raises TiingoError (message has no key)."""
    key = os.environ.get("FINTEL_TIINGO_KEY")
    if not key:
        raise TiingoError("FINTEL_TIINGO_KEY not set")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    t = ticker.upper().replace(".", "-")
    p = CACHE_DIR / f"{t}.json"
    if p.exists() and time.time() - p.stat().st_mtime < max_age_days * 86400:
        rows = json.loads(p.read_text())
    else:
        req = urllib.request.Request(
            URL.format(ticker=t, start=start),
            headers={
                "Authorization": f"Token {key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                rows = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise TiingoError(f"Tiingo HTTP {e.code} for {t}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise TiingoError(
                f"Tiingo connection error for {t}: {type(e).__name__}"
            ) from None
        p.write_text(json.dumps(rows))
    out = []
    for r in rows:
        v = r.get("adjClose")
        if v is not None:
            out.append((dt.datetime.fromisoformat(r["date"][:10]), float(v)))
    return out
