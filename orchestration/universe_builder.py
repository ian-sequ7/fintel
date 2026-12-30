"""
Build config/universe.json: all US-listed common stocks with market cap >= $10B (IPS rule D1),
unioned with the S&P 500 / Dow / Nasdaq-100 constituents so index membership is never lost.

- Market cap comes from the Yahoo equity screener (SEC share counts are unreliable: GOOGL has no
  dei shares, BRK is stale, ADR ratios). Caps and prices are used in memory only and are NEVER
  written: the public repo must not commit Yahoo data. The file holds tickers, CIK, exchange,
  name, index badges and flags. Name and exchange come from SEC company_tickers_exchange.json
  (else the index list), and `foreign` from the SEC form type of the ticker's committed shard
  (20-F/40-F/6-K), never from Yahoo fields. Membership itself uses the Yahoo cap in memory.
- Fallback when the screener fails: SEC company_tickers_exchange.json (Nasdaq/NYSE rows) plus
  Yahoo fast_info market caps. Needs FINTEL_SEC_CONTACT and is slow (see fallback_screen).
- Share classes (GOOGL/GOOG, BRK-A/BRK-B) stay as separate tickers; they share a `cik` and one is
  flagged `primary` (the most liquid class).
- Rebuilt when older than 7 days, else reused (ensure_universe).

CLI: PYTHONPATH=. python -m orchestration.universe_builder [--force] [--cik-cache PATH]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_PATH = ROOT / "config" / "universe.json"
FRONTEND_COPY = ROOT / "frontend" / "src" / "data" / "universe.json"
RULE = "US-listed, market cap >= $10B ∪ S&P500/Dow/NDX"
MIN_MARKET_CAP = 1e10
# Yahoo exchange codes: Nasdaq GS/GM/CM (NMS/NGM/NCM), NYSE (NYQ), NYSE American (ASE)
EXCHANGES = ("NMS", "NYQ", "NGM", "NCM", "ASE")
PAGE_SIZE = 250  # Yahoo rejects size > 250
MAX_AGE_DAYS = 7
SCREEN_TIMEOUT_S = 180  # whole paginated screen; yf.screen has no timeout of its own
SEC_EXCHANGE_NAMES = {"Nasdaq", "NYSE"}
SEC_EXCHANGE_URL = "https://www.sec.gov/files/company_tickers_exchange.json"

# Preferred series ("JPM-PC"), warrants/rights/units ("XYZ-WT", "XYZ-U"). Real share classes
# are a single letter ("BRK-B", "PBR-A") and are kept.
_NON_COMMON_SYMBOL = re.compile(r"-(P[A-Z]{1,2}|W|WS|WT|R|RT|U|UN)$")
# Grantor trusts / funds / SPACs that Yahoo files under EQUITY. REITs ("Realty Trust") are kept.
_NON_COMMON_NAME = re.compile(
    r"\b(ETF|ETN|Fund|Gold Trust|Silver Trust|Bitcoin Trust|Ethereum Trust|Physical|"
    r"Acquisition Corp|Blank Check|Depositary|Preferred)\b",
    re.IGNORECASE,
)

ScreenFn = Callable[..., dict]


def is_non_common(
    symbol: str, name: str | None, quote_type: str | None = "EQUITY"
) -> bool:
    """ETFs, funds, SPACs, preferreds, warrants, units."""
    if quote_type and quote_type != "EQUITY":
        return True
    return bool(
        _NON_COMMON_SYMBOL.search(symbol) or _NON_COMMON_NAME.search(name or "")
    )


def screen_us_large_caps(
    screen_fn: ScreenFn | None = None, min_cap: float = MIN_MARKET_CAP
) -> list[dict]:
    """Every US-listed equity with intraday market cap >= min_cap, paginated at Yahoo's max size.
    Raises RuntimeError when the screener returns nothing (caller decides on the fallback)."""
    if screen_fn is None:
        import yfinance as yf

        screen_fn = yf.screen
    from yfinance import EquityQuery

    query = EquityQuery(
        "and",
        [
            EquityQuery("gte", ["intradaymarketcap", min_cap]),
            EquityQuery("is-in", ["exchange", *EXCHANGES]),
        ],
    )
    rows: list[dict] = []
    while True:
        page = screen_fn(
            query,
            size=PAGE_SIZE,
            offset=len(rows),
            sortField="intradaymarketcap",
            sortAsc=False,
        )
        quotes = page.get("quotes") or []
        rows.extend(quotes)
        if not quotes or len(rows) >= page.get("total", 0):
            break
    if not rows:
        raise RuntimeError("Yahoo screener returned no rows")
    return rows


def fallback_screen(
    sec_rows: list[dict],
    cap_fn: Callable[[str], float | None] | None = None,
    min_cap: float = MIN_MARKET_CAP,
    workers: int = 8,
) -> list[dict]:
    """SEC company_tickers_exchange rows (Nasdaq/NYSE only) -> screen-shaped rows, keeping those
    whose Yahoo fast_info market cap is >= min_cap. ~10 s per 100 tickers on 8 threads, so the
    ~6,000 Nasdaq/NYSE rows take several minutes: a fallback, not the default."""
    cands = [
        r
        for r in sec_rows
        if r.get("exchange") in SEC_EXCHANGE_NAMES
        and r.get("ticker")
        and "-" not in r["ticker"]
    ]
    if cap_fn is None:
        import yfinance as yf

        def cap_fn(t: str) -> float | None:
            try:
                return yf.Ticker(t).fast_info["market_cap"]
            except Exception:
                return None

    with ThreadPoolExecutor(workers) as pool:
        caps = list(pool.map(lambda r: cap_fn(r["ticker"]), cands))
    ex = {"Nasdaq": "NMS", "NYSE": "NYQ"}
    return [
        {
            "symbol": r["ticker"].upper(),
            "longName": r.get("name"),
            "exchange": ex[r["exchange"]],
            "quoteType": "EQUITY",
            "marketCap": cap,
        }
        for r, cap in zip(cands, caps, strict=True)
        if cap and cap >= min_cap
    ]


def _clean_name(name: str | None) -> str | None:
    """The Wikipedia fallback leaks red-link text into some names."""
    return name.replace(" (page does not exist)", "") if name else name


def _norm_name(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


_SECTOR_BUCKETS = {
    "technology": "technology",
    "healthcare": "healthcare",
    "financial services": "finance",
    "financials": "finance",
    "consumer discretionary": "consumer",
    "consumer staples": "consumer",
    "consumer cyclical": "consumer",
    "consumer defensive": "consumer",
    "energy": "energy",
    "industrials": "industrials",
    "basic materials": "materials",
    "materials": "materials",
    "utilities": "utilities",
    "real estate": "real_estate",
    "communication services": "communications",
    "communications": "communications",
}


def map_sector(sector: str | None) -> str | None:
    """Wikipedia GICS sector -> the site's 10 sector buckets (None when unknown)."""
    return _SECTOR_BUCKETS.get((sector or "").lower())


FOREIGN_FORMS = {"20-F", "20-F/A", "40-F", "40-F/A", "6-K", "6-K/A"}
SHARD_DIR = ROOT / "frontend" / "public" / "data" / "sec"


def sec_exchange_rows(raw: dict) -> dict[str, dict]:
    """company_tickers_exchange.json ({fields, data}) -> ticker -> {name, exchange}."""
    fields = raw.get("fields") or []
    out: dict[str, dict] = {}
    for r in raw.get("data") or []:
        row = dict(zip(fields, r, strict=False))
        t = str(row.get("ticker") or "").upper().replace(".", "-")
        if t and t not in out:
            out[t] = {"name": row.get("name"), "exchange": row.get("exchange")}
    return out


def foreign_from_shards(tickers: list[str], shard_dir: Path = SHARD_DIR) -> dict[str, bool]:
    """ticker -> True if its latest SEC filing (committed shard) is a foreign-issuer form."""
    out: dict[str, bool] = {}
    for t in tickers:
        try:
            form = (json.loads((shard_dir / f"{t}.json").read_text()).get("sourceFiling") or {}).get("form")
        except (OSError, ValueError):
            continue
        if form:
            out[t] = form in FOREIGN_FORMS
    return out


def build_universe(
    screen_rows: list[dict],
    index_members: list[dict],
    cik_map: dict[str, int] | None = None,
    now: dt.datetime | None = None,
    sec_exchange: dict[str, dict] | None = None,
    foreign: dict[str, bool] | None = None,
) -> dict:
    """Pure assembly. `index_members`: [{ticker, name, indices}]. Market caps and volumes read
    from `screen_rows` only decide membership and rank share classes; they are not copied to the
    output, and neither are Yahoo names, exchange codes or currencies: name/exchange come from
    `sec_exchange` (SEC company_tickers_exchange) or the index list, `foreign` from SEC forms."""
    cik_map = cik_map or {}
    sec_exchange = sec_exchange or {}
    foreign = foreign or {}
    by_ticker: dict[str, dict] = {}
    for q in screen_rows:
        sym = (q.get("symbol") or "").upper()
        yname = q.get("longName") or q.get("shortName")  # in memory only (non-common filter)
        # Preferreds/depositary shares are screened in on the issuer's cap but carry no marketCap
        # of their own (all 39 such rows in the 2026-12-26 screen were preferreds).
        if not sym or not q.get("marketCap") or is_non_common(sym, yname, q.get("quoteType")):
            continue
        by_ticker[sym] = {
            "ticker": sym,
            "name": None,
            "exchange": None,
            "indices": [],
            "_rank": (q.get("averageDailyVolume3Month") or 0, q.get("marketCap") or 0),
        }
    for m in index_members:
        sym = m["ticker"].upper()
        row = by_ticker.setdefault(
            sym,
            {
                "ticker": sym,
                "name": None,
                "exchange": None,
                "indices": [],
                "_rank": (0, 0),
            },
        )
        row["sector"] = m.get("sector") or row.get("sector")
        row["indices"] = sorted(set(row["indices"]) | set(m.get("indices", [])))
        row["name"] = row["name"] or _clean_name(m.get("name"))

    for row in by_ticker.values():
        key = row["ticker"].replace(".", "-")
        row["cik"] = cik_map.get(key)
        sec = sec_exchange.get(key) or {}
        row["name"] = sec.get("name") or row["name"] or row["ticker"]
        row["exchange"] = sec.get("exchange")
        row["foreign"] = foreign.get(row["ticker"])
    groups: dict[object, list[dict]] = {}
    for row in by_ticker.values():
        key = (
            row["cik"] if row["cik"] is not None else ("name", _norm_name(row["name"]))
        )
        groups.setdefault(key, []).append(row)
    for members in groups.values():
        best = max(members, key=lambda r: (r["_rank"], -len(r["ticker"]), r["ticker"]))
        for r in members:
            r["primary"] = r is best

    tickers = [
        {
            k: r[k]
            for k in (
                "ticker",
                "cik",
                "exchange",
                "name",
                "indices",
                "foreign",
                "primary",
            )
        }
        | {"sector": r.get("sector")}
        for r in sorted(by_ticker.values(), key=lambda r: r["ticker"])
    ]
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "generatedAt": now.isoformat(timespec="seconds"),
        "rule": RULE,
        "count": len(tickers),
        "tickers": tickers,
    }


# ---------------------------------------------------------------------------
# I/O wrappers
# ---------------------------------------------------------------------------


def index_members() -> list[dict]:
    """S&P 500 / Dow / Nasdaq-100 constituents from the existing provider."""
    from adapters.universe import get_universe_provider

    return [
        {
            "ticker": t,
            "name": i.name,
            "indices": i.index_badges,
            "sector": map_sector(i.sector),
        }
        for t, i in get_universe_provider().get_universe().items()
    ]


def load_cik_map(cache_path: Path | None = None) -> dict[str, int]:
    """ticker -> CIK. Live SEC fetch (needs FINTEL_SEC_CONTACT), else a previously cached
    company_tickers.json at `cache_path`, else empty (CIKs stay null)."""
    from adapters import sec_facts

    try:
        return sec_facts.ticker_cik_map()
    except sec_facts.SecError as e:
        log.warning("SEC tickers unavailable (%s); trying cache", e)
    if cache_path and cache_path.exists():
        data = json.loads(cache_path.read_text())
        return {
            r["ticker"].upper().replace(".", "-"): int(r["cik_str"])
            for r in data.values()
        }
    return {}


def read_universe(path: Path = UNIVERSE_PATH) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def is_fresh(
    universe: dict | None,
    now: dt.datetime | None = None,
    max_age_days: int = MAX_AGE_DAYS,
) -> bool:
    if not universe or not universe.get("tickers"):
        return False
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        made = dt.datetime.fromisoformat(universe["generatedAt"])
    except (KeyError, ValueError):
        return False
    return now - made < dt.timedelta(days=max_age_days)


def universe_tickers(path: Path = UNIVERSE_PATH) -> list[str] | None:
    """Sorted tickers from the universe file; None when missing/empty (caller falls back)."""
    u = read_universe(path)
    return sorted(t["ticker"] for t in u["tickers"]) if u and u.get("tickers") else None


def write_universe(
    universe: dict,
    path: Path = UNIVERSE_PATH,
    frontend_copy: Path | None = FRONTEND_COPY,
) -> None:
    path.write_text(json.dumps(universe, indent=1) + "\n")
    if frontend_copy is not None:  # the Astro build cannot import outside frontend/
        shutil.copyfile(path, frontend_copy)


def _run_with_timeout(fn: Callable[[], list[dict]], timeout_s: float) -> list[dict]:
    """Run fn in a daemon thread so a hung request cannot outlive the caller's deadline."""
    box: dict[str, object] = {}

    def target() -> None:
        try:
            box["rows"] = fn()
        except BaseException as e:  # re-raised in the caller
            box["err"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        raise TimeoutError(f"Yahoo screener exceeded {timeout_s:.0f}s")
    if "err" in box:
        raise box["err"]  # type: ignore[misc]
    return box["rows"]  # type: ignore[return-value]


def build(cik_cache: Path | None = None, allow_fallback: bool = True) -> dict:
    """Screener first, SEC+fast_info fallback, always unioned with the index members.
    The fallback takes minutes, so CI passes allow_fallback=False and keeps the stale file."""
    try:
        rows = _run_with_timeout(screen_us_large_caps, SCREEN_TIMEOUT_S)
    except Exception as e:
        if not allow_fallback:
            raise
        log.warning("Yahoo screener failed (%s); using SEC list fallback", e)
        from adapters import sec_facts

        raw = sec_facts._cached(
            "company_tickers_exchange.json", SEC_EXCHANGE_URL, 24 * 7
        )
        fields = raw["fields"]
        rows = fallback_screen([dict(zip(fields, r, strict=True)) for r in raw["data"]])
    try:
        from adapters import sec_facts

        sec_ex = sec_exchange_rows(sec_facts._cached("company_tickers_exchange.json", SEC_EXCHANGE_URL, 24 * 7))
    except Exception as e:  # names fall back to the index list / ticker
        log.warning("SEC company_tickers_exchange unavailable (%s)", e)
        sec_ex = {}
    members = index_members()
    tickers = sorted({(q.get("symbol") or "").upper() for q in rows} | {m["ticker"].upper() for m in members})
    return build_universe(rows, members, load_cik_map(cik_cache), sec_exchange=sec_ex, foreign=foreign_from_shards(tickers))


def ensure_universe(
    force: bool = False,
    path: Path = UNIVERSE_PATH,
    cik_cache: Path | None = None,
    allow_fallback: bool = True,
) -> dict | None:
    """Reuse the file when under a week old, else rebuild. Never raises: on failure the stale
    file (or None) is returned so the pipeline can fall back to allStocks."""
    current = read_universe(path)
    if not force and is_fresh(current):
        return current
    try:
        fresh = build(cik_cache, allow_fallback)
        write_universe(fresh, path, FRONTEND_COPY if path == UNIVERSE_PATH else None)
    except Exception as e:
        log.warning(
            "universe rebuild failed (%s); keeping %s",
            e,
            "stale file" if current else "nothing",
        )
        return current
    return fresh


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument(
        "--force", action="store_true", help="rebuild even if under 7 days old"
    )
    ap.add_argument(
        "--cik-cache",
        type=Path,
        help="cached company_tickers.json to use when SEC is unreachable",
    )
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    u = ensure_universe(args.force, cik_cache=args.cik_cache)
    if not u:
        log.error("universe unavailable")
        return 1
    log.info("%d tickers, generated %s", u["count"], u["generatedAt"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
