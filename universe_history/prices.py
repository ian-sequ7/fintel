"""Quota-aware, resumable Tiingo price download for matched listings."""

from __future__ import annotations

import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import config

URL = ("https://api.tiingo.com/tiingo/daily/{symbol}/prices"
       "?startDate={start}&endDate={end}&resampleFreq=daily")
DATE_TOLERANCE = dt.timedelta(days=30)


class RateLimited(Exception):
    pass


class HttpFailure(Exception):
    def __init__(self, code: int):
        super().__init__(f"HTTP {code}")
        self.code = code


def price_path(data_dir: Path, symbol: str, start: str) -> Path:
    # The start date keeps two companies that used one ticker apart.
    return data_dir / "prices" / f"{symbol}_{start}.json"


def _http_get(url: str, key: str) -> list[dict]:
    req = urllib.request.Request(url, headers={"Authorization": f"Token {key}"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RateLimited from None
        raise HttpFailure(e.code) from None


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    tmp.replace(path)


def _status(rows: list[dict], start: str, end: str) -> str:
    """'mismatch' when the series does not cover the listing, e.g. a reused ticker."""
    if not rows:
        return "empty"
    first, last = (dt.date.fromisoformat(rows[i]["date"][:10]) for i in (0, -1))
    ok = (first <= dt.date.fromisoformat(start) + DATE_TOLERANCE
          and last >= dt.date.fromisoformat(end) - DATE_TOLERANCE)
    return "ok" if ok else "mismatch"


def targets(universe: dict, delisted_only: bool = False) -> list[tuple[str, str, str]]:
    """(symbol, start, end), delisted companies first, then by largest float."""
    entries = sorted((e for e in universe["entries"] if e["ticker"]),
                     key=lambda e: (not e["delisted"], -max(e["floats"].values())))
    return list(dict.fromkeys(
        (e["ticker"], e["first_price_date"], e["last_price_date"])
        for e in entries if e["delisted"] or not delisted_only))


def pending(data_dir: Path, wanted: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    return [t for t in wanted if not price_path(data_dir, t[0], t[1]).exists()]


def fetch(
    wanted: list[tuple[str, str, str]],
    key: str,
    data_dir: Path = config.DATA_DIR,
    max_symbols: int = config.MAX_SYMBOLS,
    per_hour: int = config.MAX_PER_HOUR,
    per_day: int = config.MAX_PER_DAY,
    http_get: Callable[[str, str], list[dict]] = _http_get,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> dict:
    """Download what is not cached. The ledger makes the limits hold across restarts."""
    ledger_path = data_dir / "tiingo_ledger.json"
    ledger = (json.loads(ledger_path.read_text()) if ledger_path.exists()
              else {"months": {}, "requests": []})
    todo = pending(data_dir, wanted)
    fetched, failed, used = 0, [], set()
    for symbol, start, end in todo:
        month = dt.datetime.fromtimestamp(now(), dt.timezone.utc).strftime("%Y-%m")
        monthly = set(ledger["months"].get(month, []))
        if symbol not in used and (
                len(used) >= max_symbols
                or (symbol not in monthly and len(monthly) >= max_symbols)):
            continue
        for window, limit in ((3600, per_hour), (86400, per_day)):
            recent = sorted(t for t in ledger["requests"] if t > now() - window)
            if len(recent) >= limit:
                wait = recent[-limit] + window - now() + 1
                log(f"Rate cap ({limit} per {window // 3600}h): sleeping {wait / 60:.0f} min")
                sleep(wait)
        used.add(symbol)
        ledger["months"][month] = sorted(monthly | {symbol})
        ledger["requests"] = [t for t in ledger["requests"] if t > now() - 86400] + [now()]
        _write_json(ledger_path, ledger)
        try:
            rows = http_get(URL.format(symbol=symbol, start=start, end=end), key)
        except RateLimited:
            log("Tiingo returned 429: stopping; rerun later to resume")
            break
        except HttpFailure as e:
            if e.code in (401, 403):
                log(f"Tiingo HTTP {e.code}: check the key; stopping")
                break
            if e.code != 404:  # transient: leave uncached so the next run retries
                failed.append(symbol)
                log(f"{symbol}: HTTP {e.code}, will retry next run")
                continue
            rows = []
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            failed.append(symbol)
            log(f"{symbol}: {type(e).__name__}, will retry next run")
            continue
        status = _status(rows, start, end)
        _write_json(price_path(data_dir, symbol, start), {"status": status, "rows": rows})
        fetched += 1
        log(f"{symbol} {start}..{end}: {status}, {len(rows)} rows")
    left = pending(data_dir, wanted)
    log(f"Fetched {fetched}, failed {len(failed)}, left {len(left)} of {len(wanted)}")
    return {"fetched": fetched, "failed": failed, "left": left}


def key_from_env() -> str:
    key = os.environ.get("FINTEL_TIINGO_KEY", "").strip()
    if not key:
        raise SystemExit("FINTEL_TIINGO_KEY not set")
    return key
