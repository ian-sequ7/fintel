"""Quota-aware, resumable Tiingo price download for matched listings."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import config
from .files import write_atomic

URL = (
    "https://api.tiingo.com/tiingo/daily/{symbol}/prices"
    "?startDate={start}&endDate={end}&resampleFreq=daily"
)
DATE_TOLERANCE = dt.timedelta(days=30)


class RateLimited(Exception):
    pass


class BadBody(Exception):
    """A 200 response that is not a price list, such as a quota message."""


class HttpFailure(Exception):
    def __init__(self, code: int):
        super().__init__(f"HTTP {code}")
        self.code = code


def tiingo_path(data_dir: Path, symbol: str, start: str) -> Path:
    # The start date keeps two companies that used one ticker apart.
    return data_dir / "prices" / f"{symbol}_{start}.json"


def price_path(data_dir: Path, symbol: str, start: str) -> Path:
    """The series that is read: a usable Yahoo cache (living companies only), else Tiingo."""
    yahoo = data_dir / "prices_yahoo" / f"{symbol}_{start}.json"
    if yahoo.exists() and json.loads(yahoo.read_text())["status"] == "ok":
        return yahoo
    return tiingo_path(data_dir, symbol, start)


def _http_get(url: str, key: str) -> list[dict]:
    req = urllib.request.Request(url, headers={"Authorization": f"Token {key}"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RateLimited from None
        raise HttpFailure(e.code) from None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise BadBody from None


def _write_json(path: Path, value) -> None:
    write_atomic(path, json.dumps(value))


Target = tuple[
    str, str, str, int, int
]  # symbol, start, end, first SEC year, last SEC year


def _status(
    rows: list[dict], start: str, end: str, first_year: int, last_year: int
) -> str:
    """'mismatch' when the series misses the listing or the filing span (a reused ticker)."""
    if not rows:
        return "empty"
    first, last = (dt.date.fromisoformat(rows[i]["date"][:10]) for i in (0, -1))
    ok = (
        first <= dt.date.fromisoformat(start) + DATE_TOLERANCE
        and last >= dt.date.fromisoformat(end) - DATE_TOLERANCE
        and first.year <= first_year
        and last.year >= last_year
    )
    return "ok" if ok else "mismatch"


def clipped(target: Target) -> tuple[str, int]:
    """(first date to request, first SEC year the series must cover) for one target."""
    symbol, start, end, first_year, _ = target
    cut = config.history_start(symbol, end)
    if cut and cut > start:
        return cut, max(first_year, int(cut[:4]))
    return start, first_year


def _span(entry: dict) -> tuple[int, int]:
    """SEC years the series must cover; partial coverage starts at the listing."""
    first = entry["first_year"]
    if entry.get("partial_coverage"):
        first = max(first, int(entry["first_price_date"][:4]))
    return first, entry["last_year"]


def targets(universe: dict, delisted_only: bool = False) -> list[Target]:
    """Delisted companies first, then by largest float."""
    entries = sorted(
        (e for e in universe["entries"] if e["ticker"]),
        key=lambda e: (not e["delisted"], -max(e["floats"].values())),
    )
    return list(
        dict.fromkeys(
            (e["ticker"], e["first_price_date"], e["last_price_date"], *_span(e))
            for e in entries
            if e["delisted"] or not delisted_only
        )
    )


def pending(data_dir: Path, wanted: list[Target]) -> list[Target]:
    return [t for t in wanted if not tiingo_path(data_dir, t[0], t[1]).exists()]


def fetch(
    wanted: list[Target],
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
    ledger = (
        json.loads(ledger_path.read_text())
        if ledger_path.exists()
        else {"months": {}, "requests": []}
    )
    max_symbols = min(max_symbols, config.PLAN_SYMBOLS)
    todo = pending(data_dir, wanted)
    fetched, failed, used = 0, [], set()
    for symbol, start, end, first_year, last_year in todo:
        month = dt.datetime.fromtimestamp(now(), dt.timezone.utc).strftime("%Y-%m")
        monthly = set(ledger["months"].get(month, []))
        if symbol not in used and (
            len(used) >= max_symbols
            or (symbol not in monthly and len(monthly) >= max_symbols)
        ):
            continue
        for window, limit in ((3600, per_hour), (86400, per_day)):
            recent = sorted(t for t in ledger["requests"] if t > now() - window)
            if len(recent) >= limit:
                wait = recent[-limit] + window - now() + 1
                log(
                    f"Rate cap ({limit} per {window // 3600}h): sleeping {wait / 60:.0f} min"
                )
                sleep(wait)
        before = {
            "months": dict(ledger["months"]),
            "requests": list(ledger["requests"]),
        }
        used.add(symbol)
        since, first_needed = clipped((symbol, start, end, first_year, last_year))
        ledger["months"][month] = sorted(monthly | {symbol})
        ledger["requests"] = [t for t in ledger["requests"] if t > now() - 86400] + [
            now()
        ]
        _write_json(ledger_path, ledger)
        try:
            rows = http_get(URL.format(symbol=symbol, start=since, end=end), key)
            if not isinstance(rows, list):
                raise BadBody
        except BadBody:
            _write_json(ledger_path, before)
            log(f"{symbol}: Tiingo sent no price list (quota message?): stopping")
            break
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
        except (OSError, ValueError, http.client.HTTPException) as e:
            failed.append(symbol)
            log(f"{symbol}: {type(e).__name__}, will retry next run")
            continue
        status = _status(rows, since, end, first_needed, last_year)
        _write_json(
            tiingo_path(data_dir, symbol, start), {"status": status, "rows": rows}
        )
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
