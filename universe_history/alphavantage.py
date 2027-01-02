"""Alpha Vantage delisted-symbol list: a named, dated source for dead companies.

LISTING_STATUS is on the free tier. Its prices are not, so only the list is used.
"""

from __future__ import annotations

import csv
import datetime as dt
import http.client
import io
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import config
from .files import write_atomic

URL = "https://www.alphavantage.co/query?"
HEADER = "symbol,name,exchange,assetType,ipoDate,delistingDate,status"
# Legal forms only: "Acme Holdings" and "Acme Corp" may be different companies.
_LEGAL = {
    "INC",
    "INCORPORATED",
    "CORP",
    "CORPORATION",
    "CO",
    "COMPANY",
    "LTD",
    "LIMITED",
    "PLC",
    "LLC",
    "LP",
    "THE",
}
_LOOSE = _LEGAL | {"HOLDINGS", "HOLDING", "GROUP", "NEW"}
_SECURITY = re.compile(
    r"\b(CLASS [A-Z]|COMMON STOCK|COMMON SHARES|ORDINARY SHARES)\b.*"
)


@dataclass(frozen=True)
class Row:
    symbol: str
    name: str
    exchange: str
    asset: str
    ipo: dt.date | None
    delisted: dt.date | None


@dataclass(frozen=True)
class Index:
    exact: dict[str, list[Row]]  # dated stocks by name without legal forms
    loose: dict[str, list[Row]]  # the same, also without Holdings / Group
    symbols: dict[str, set[Row]]  # every row of every asset type, to detect reuse

    def __bool__(self) -> bool:
        return bool(self.symbols)


def normalize_name(name: str, drop: set[str] = _LEGAL) -> str:
    text = re.sub(
        r"/[A-Z]{2,3}/?", " ", name.upper()
    )  # SEC state suffixes: /DE/, /NEW/
    text = text.replace("&", " AND ").replace("'", "").replace(".", "")
    text = _SECURITY.sub(" ", re.sub(r"[^A-Z0-9 ]", " ", text))
    return " ".join(w for w in text.split() if w not in drop)


def _date(value: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def load_rows(av_dir: Path) -> list[Row]:
    """Every row of every cached CSV, all asset types."""
    rows = set()
    for path in sorted(av_dir.glob("*.csv")):
        for r in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))):
            symbol = r["symbol"].strip().upper().replace(".", "-")
            rows.add(
                Row(
                    symbol,
                    r["name"],
                    r["exchange"],
                    r["assetType"],
                    _date(r["ipoDate"]),
                    _date(r["delistingDate"]),
                )
            )
    return sorted(rows, key=lambda x: (x.symbol, str(x.ipo), str(x.delisted), x.name))


def by_name(rows: list[Row]) -> Index:
    index = Index({}, {}, {})
    for row in rows:
        index.symbols.setdefault(row.symbol, set()).add(row)
        if row.asset == "Stock" and row.ipo and row.delisted:
            index.exact.setdefault(normalize_name(row.name), []).append(row)
            index.loose.setdefault(normalize_name(row.name, _LOOSE), []).append(row)
    return index


def candidates(
    name: str,
    first_year: int,
    anchors: list[str],
    index: Index,
    former_names: list[dict] = (),
) -> tuple[list[Row], bool]:
    """(rows listed by the first SEC year and delisted near an anchor date, name is exact).

    A former name counts only for a delisting within its own span. Without an exact or
    former-name row, rows with a merely similar name are returned as not exact.
    """
    days = [dt.date.fromisoformat(a) for a in anchors]
    grace = dt.timedelta(days=config.AV_DELIST_DAYS)

    def dated(rows):
        return [
            r
            for r in dict.fromkeys(rows)
            if r.ipo.year <= first_year
            and any(abs(r.delisted - d) <= grace for d in days)
        ]

    named = list(index.exact.get(normalize_name(name), []))
    for former in former_names:
        start, end = _date(former["from"]), _date(former["to"])
        if start and end:
            rows = index.exact.get(normalize_name(former["name"]), [])
            named += [r for r in rows if start <= r.delisted <= end + grace]
    exact = dated(named)
    if exact:
        return exact, True
    return dated(index.loose.get(normalize_name(name, _LOOSE), [])), False


def _http_get(params: dict) -> str:
    with urllib.request.urlopen(URL + urllib.parse.urlencode(params), timeout=60) as r:
        return r.read().decode("utf-8")


def fetch(
    dates: list[str | None],
    key: str,
    av_dir: Path,
    refresh: bool = False,
    http_get: Callable[[dict], str] = _http_get,
    log: Callable[[str], None] = print,
) -> int:
    """Cache one delisted CSV per date (None: the current list). Returns the failure count.

    Nothing from a response or an exception is logged: both can carry the key.
    """
    failed = requests = 0
    for date in dates:
        path = av_dir / f"delisted_{date or 'latest'}.csv"
        if path.exists() and not refresh:
            log(f"{path.name}: cached")
            continue
        if requests >= config.AV_MAX_REQUESTS:
            log(f"Stopped at {requests} requests; rerun tomorrow for the rest")
            break
        requests += 1
        params = {"function": "LISTING_STATUS", "state": "delisted", "apikey": key}
        if date:
            params["date"] = date
        try:
            body = http_get(params)
        except (OSError, ValueError, http.client.HTTPException) as e:
            failed += 1
            log(f"{path.name}: {type(e).__name__}")
            continue
        if not body.startswith(HEADER):
            failed += 1
            log(f"{path.name}: no CSV returned (bad key or daily limit?); stopping")
            break
        write_atomic(path, body)
        log(f"{path.name}: {max(len(body.splitlines()) - 1, 0)} rows")
    return failed
