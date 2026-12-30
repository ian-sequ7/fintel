"""
Live local data sidecar for the stock terminal.

Serves Yahoo-derived data (via yfinance) as JSON on 127.0.0.1 only. The data is
fetched on demand and cached under data/cache/live/ (gitignored). Nothing here is
ever committed: this is the "live local fetch" half of the data policy.

Run:  python cli.py live          (or: python -m fintel live)
Env:  FINTEL_LIVE_PORT (default 8765)

Routes (GET, JSON):
    /health
    /quote/{T}  /chart/{T}?range=...  /stats/{T}  /analysis/{T}
    /news/{T}   /profile/{T}          /heatmap
    /fit/{T}    private D4/D5/G7 checks; 404 unless FINTEL_PRIVATE_PORTFOLIO is set
    /gates/{T}  live D1/D2/D3/G4/G6 values   /marketnews  RSS market headlines
    /marketdrawdown  rule C market input: VTI % below its 52-week high (live, never committed)
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time as _time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, time, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import yfinance as yf

from adapters.cache import PersistentCache
from orchestration.universe_builder import map_sector

logger = logging.getLogger(__name__)

BIND_HOST = "127.0.0.1"  # never configurable: the sidecar must not leave the machine
DEFAULT_PORT = 8765
SOURCE = "Yahoo Finance via yfinance (unofficial)"

ROOT = Path(__file__).resolve().parent.parent
CACHE_DB = ROOT / "data" / "cache" / "live" / "live_cache.db"
UNIVERSE_JSON = ROOT / "config" / "universe.json"
# FINTEL_LOCAL_DIR redirects the gitignored local caches (tests point it at a temp dir so a
# background caps refresh can never overwrite the owner's real cache).
LOCAL_DIR = Path(os.environ.get("FINTEL_LOCAL_DIR") or ROOT / "data" / "local")
LOCAL_SECTORS = LOCAL_DIR / "sectors.json"
LOCAL_CAPS = LOCAL_DIR / "caps.json"
CAPS_TTL = 24 * 3600
CAPS_BUDGET = 60.0
# A cold cache (~930 names) is refilled over several heatmap loads, stalest first, with a few
# workers: a 16-wide burst of fast_info calls is the pattern that got the owner's IP rate-limited.
CAPS_MAX_PER_REFILL = 150
CAPS_WORKERS = 4

TICKER_RE = re.compile(r"^[A-Z0-9.\-]{1,10}$")
_NY = ZoneInfo("America/New_York")

# range -> (yfinance period, interval, cache ttl seconds)
CHART_RANGES: dict[str, tuple[str, str, int]] = {
    "1d": ("1d", "5m", 60),
    "5d": ("5d", "15m", 60),
    "1mo": ("1mo", "1h", 300),
    "6mo": ("6mo", "1d", 6 * 3600),
    "1y": ("1y", "1d", 6 * 3600),
    # 3y daily gives SMA200 enough lookback for the 1M..1Y chart views
    "3y": ("3y", "1d", 6 * 3600),
    "5y": ("5y", "1wk", 6 * 3600),
    "10y": ("10y", "1mo", 6 * 3600),
    "max": ("max", "1mo", 6 * 3600),
}
INTRADAY_INTERVALS = {"5m", "15m", "1h"}

TTL_SECONDS = {
    "stats": 6 * 3600,
    "analysis": 12 * 3600,
    "news": 15 * 60,
    "profile": 7 * 86400,
    "heatmap": 300,
    "gates": 6 * 3600,
    "marketnews": 15 * 60,
    "marketdrawdown": 15 * 60,
}
QUOTE_TTL_OPEN = 15
QUOTE_TTL_CLOSED = 300
SECTIONS = ("quote", "chart", "stats", "analysis", "news", "profile", "gates")

REQUEST_TIMEOUT = 25.0
# A stale fallback older than this is not served (and is purged at start-up): a days-old quote
# shown as "as of 10:31" misled more than an error would.
STALE_MAX = timedelta(days=7)
# Rate-limit retries for /gates: 4 sections x (1 + 3)s stays under REQUEST_TIMEOUT
# (the pipeline's 4/12/30s backoffs would outlive the request and cache a late result).
GATES_BACKOFF_S = (1.0, 3.0)
HEATMAP_WAIT = 8.0  # a cold heatmap request answers "warming" after this, never hangs
HEATMAP_RETRY_AFTER = 15.0  # after a failed refresh, serve the error instead of re-hammering Yahoo
FIT_TIMEOUT = 90.0  # weekly history for the candidate plus every compared holding
FIT_TTL_SECONDS = 6 * 3600
SURPRISES_WANTED = 8


class LiveError(Exception):
    """Error with an HTTP status, rendered as a JSON error body."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def market_state(now: datetime | None = None) -> str:
    """Clock-derived US equity session: PRE | REGULAR | POST | CLOSED.

    Ignores exchange holidays (they read as REGULAR on a holiday weekday).
    """
    now = (now or datetime.now(timezone.utc)).astimezone(_NY)
    if now.weekday() >= 5:
        return "CLOSED"
    t = now.time()
    if time(9, 30) <= t < time(16, 0):
        return "REGULAR"
    if time(4, 0) <= t < time(9, 30):
        return "PRE"
    if time(16, 0) <= t < time(20, 0):
        return "POST"
    return "CLOSED"


def _clean(v: Any) -> Any:
    """Make a value strictly JSON-safe: NaN/inf -> None, numpy/pandas -> builtins."""
    if v is None:
        return None
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, bool | str):
        return v
    if hasattr(v, "isoformat"):  # datetime, date, Timestamp
        return v.isoformat() if v == v else None  # NaT != NaT
    if hasattr(v, "item"):  # numpy scalar
        return _clean(v.item())
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    return str(v)


def _f(v: Any) -> float | None:
    out = _clean(v)
    return float(out) if isinstance(out, int | float) else None


def _epoch_to_iso(v: Any) -> str | None:
    if not isinstance(v, int | float) or isinstance(v, bool):
        return None
    return datetime.fromtimestamp(v, timezone.utc).date().isoformat()


def _yahoo_symbol(ticker: str) -> str:
    """Universe files use BRK.B; Yahoo uses BRK-B."""
    return ticker.replace(".", "-")


def validate_ticker(raw: str) -> str:
    t = raw.upper()
    if not TICKER_RE.fullmatch(t):  # fullmatch: `$` would accept a trailing newline
        raise LiveError(400, f"Invalid ticker {raw!r}: expected {TICKER_RE.pattern}")
    return t


# ---------------------------------------------------------------------------
# Fetchers: sym -> dict of payload fields. These are the only yfinance callers.
# ---------------------------------------------------------------------------


def _fi_get(fi: Any, key: str) -> Any:
    try:
        return fi[key]
    except (KeyError, TypeError):
        return None


def _fetch_quote(sym: str) -> dict:
    try:
        fi = yf.Ticker(sym).fast_info
        price = _f(fi["lastPrice"])
        # regularMarketPreviousClose = prior regular-session daily close (same 1y daily request as
        # lastPrice/yearHigh). fast_info "previousClose" is the prior day's last HOURLY close
        # including after-hours trading (MSFT 2026-12-29: 464.78 vs the real close 463.73), which
        # made the header's day change disagree with the chart.
        prev = _f(_fi_get(fi, "regularMarketPreviousClose")) or _f(fi["previousClose"])
    except Exception as e:  # yfinance raises assorted types for unknown symbols
        raise LiveError(404, f"No quote data for {sym}: {e}") from e
    if price is None:
        raise LiveError(404, f"No quote data for {sym}")
    change = price - prev if prev else None
    return {
        "price": price,
        "previousClose": prev,
        "change": change,
        "changePct": (change / prev * 100) if change is not None and prev else None,
        "dayLow": _f(fi["dayLow"]),
        "dayHigh": _f(fi["dayHigh"]),
        "yearLow": _f(fi["yearLow"]),
        "yearHigh": _f(fi["yearHigh"]),
        "volume": _f(fi["lastVolume"]),
        "avgVolume": _f(fi["threeMonthAverageVolume"]),
        "marketCap": _f(fi["marketCap"]),
        "currency": _clean(fi["currency"]),
        "marketState": market_state(),
        "marketStateSource": "clock (ignores holidays)",
    }


def _fetch_chart(sym: str, rng: str) -> dict:
    period, interval, _ = CHART_RANGES[rng]
    df = yf.Ticker(sym).history(period=period, interval=interval, timeout=20)
    if df is None or df.empty:
        raise LiveError(404, f"No chart data for {sym} ({rng})")
    intraday = interval in INTRADAY_INTERVALS
    bars = []
    for ts, row in df.iterrows():
        o, h, low, c = (_f(row[k]) for k in ("Open", "High", "Low", "Close"))
        if c is None:
            continue
        bars.append(
            {
                # lightweight-charts: epoch seconds intraday, YYYY-MM-DD otherwise
                "time": int(ts.timestamp()) if intraday else ts.strftime("%Y-%m-%d"),
                "open": o,
                "high": h,
                "low": low,
                "close": c,
                "volume": _f(row["Volume"]),
            }
        )
    return {"range": rng, "interval": interval, "intraday": intraday, "bars": bars}


def _fetch_stats(sym: str) -> dict:
    t = yf.Ticker(sym)
    try:
        info = t.info
    except Exception as e:
        raise LiveError(502, f"Yahoo info failed for {sym}: {e}") from e
    if not info or len(info) < 5:
        raise LiveError(404, f"No stats for {sym}")
    next_earnings = None
    try:
        dates = (t.calendar or {}).get("Earnings Date") or []
        next_earnings = _clean(dates[0]) if dates else None
    except Exception as e:
        logger.warning("calendar failed for %s: %s", sym, e)
    short_frac = _f(info.get("shortPercentOfFloat"))
    return {
        "marketCap": _f(info.get("marketCap")),
        "trailingPE": _f(info.get("trailingPE")),
        "forwardPE": _f(info.get("forwardPE")),
        # Yahoo exposes PEG as pegRatio (trailingPegRatio is usually null)
        "pegRatio": _f(info.get("trailingPegRatio")) or _f(info.get("pegRatio")),
        "priceToBook": _f(info.get("priceToBook")),
        "trailingEps": _f(info.get("trailingEps")),
        "forwardEps": _f(info.get("forwardEps")),
        # yfinance 1.0 already returns dividendYield in percent (AAPL 0.31 = 0.31%)
        "dividendYieldPct": _f(info.get("dividendYield")),
        "dividendRate": _f(info.get("dividendRate")),
        "payoutRatio": _f(info.get("payoutRatio")),
        "exDividendDate": _epoch_to_iso(info.get("exDividendDate")),
        "beta": _f(info.get("beta")),
        "profitMargin": _f(info.get("profitMargins")),
        "fiftyTwoWeekHigh": _f(info.get("fiftyTwoWeekHigh")),
        "fiftyTwoWeekLow": _f(info.get("fiftyTwoWeekLow")),
        "sharesOutstanding": _f(info.get("sharesOutstanding")),
        "floatShares": _f(info.get("floatShares")),
        "sharesShort": _f(info.get("sharesShort")),
        "shortPercentOfFloatPct": short_frac * 100 if short_frac is not None else None,
        "shortRatio": _f(info.get("shortRatio")),
        "avgVolume": _f(info.get("averageVolume")),
        "nextEarningsDate": next_earnings,
    }


def _frame_rows(df: Any, index_name: str) -> list[dict]:
    if df is None or getattr(df, "empty", True):
        return []
    return [
        {index_name: str(idx), **_clean(row.to_dict())} for idx, row in df.iterrows()
    ]


def _fetch_analysis(sym: str) -> dict:
    t = yf.Ticker(sym)
    errors: list[str] = []

    def attempt(name: str, fn: Callable[[], Any], default: Any) -> Any:
        try:
            return fn()
        except Exception as e:
            errors.append(f"{name}: {e}")
            return default

    eps = attempt(
        "earnings_estimate", lambda: _frame_rows(t.earnings_estimate, "period"), []
    )
    rev = attempt(
        "revenue_estimate", lambda: _frame_rows(t.revenue_estimate, "period"), []
    )
    trend = attempt(
        "recommendations", lambda: _frame_rows(t.recommendations, "period"), []
    )
    targets = attempt(
        "price_targets", lambda: _clean(dict(t.analyst_price_targets or {})), {}
    )

    def surprises() -> list[dict]:
        ed = t.get_earnings_dates(limit=24)
        if ed is None or ed.empty:
            return []
        done = (
            ed[ed["Reported EPS"].notna()]
            .sort_index(ascending=False)
            .head(SURPRISES_WANTED)
        )
        return [
            {
                "date": idx.date().isoformat(),
                "epsEstimate": _f(r["EPS Estimate"]),
                "epsActual": _f(r["Reported EPS"]),
                "surprisePct": _f(r["Surprise(%)"]),
            }
            for idx, r in done.iterrows()
        ]

    surp = attempt("earnings_dates", surprises, [])
    if not (eps or rev or trend or surp or targets):
        raise LiveError(
            404 if not errors else 502, f"No analysis data for {sym}: {errors}"
        )
    return {
        "earningsEstimate": eps,
        "revenueEstimate": rev,
        "surprises": surp,
        "surprisesWanted": SURPRISES_WANTED,
        "recommendationTrend": trend,
        "priceTargets": targets,
        "errors": errors,
    }


def _fetch_news(sym: str) -> dict:
    # Ticker.news is broken in yfinance 1.0 (Yahoo's ncp endpoint returns 404),
    # so use the search-backed news feed, which still works.
    try:
        raw = yf.Search(sym, news_count=15).news
    except Exception as e:
        raise LiveError(502, f"Yahoo news failed for {sym}: {e}") from e
    items = []
    dropped = 0
    base = sym.split(".")[0].split("-")[0].upper()
    for n in raw or []:
        # yf.Search(sym) returns market-wide stories too (MSFT: Palo Alto, IonQ, Oracle...). Keep
        # items tagged with this ticker; untagged items only if the title names the symbol.
        related = [str(t).upper() for t in (n.get("relatedTickers") or [])]
        if related:
            if sym.upper() not in related and base not in related:
                dropped += 1
                continue
        elif not re.search(rf"\b{re.escape(base)}\b", str(n.get("title") or "")):
            dropped += 1
            continue
        ts = n.get("providerPublishTime")
        items.append(
            {
                "title": n.get("title"),
                "publisher": n.get("publisher"),
                "link": n.get("link"),
                "publishedAt": datetime.fromtimestamp(ts, timezone.utc).isoformat()
                if isinstance(ts, int | float)
                else None,
            }
        )
    return {"items": items, "droppedUnrelated": dropped}


def _fetch_profile(sym: str) -> dict:
    try:
        info = yf.Ticker(sym).info
    except Exception as e:
        raise LiveError(502, f"Yahoo info failed for {sym}: {e}") from e
    if not info or len(info) < 5:
        raise LiveError(404, f"No profile for {sym}")
    _remember_sector(sym.replace("-", "."), info.get("sector"))
    officers = [
        {k: _clean(o.get(k)) for k in ("name", "title", "age", "totalPay")}
        for o in (info.get("companyOfficers") or [])[:10]
    ]
    hq = ", ".join(
        str(p) for p in (info.get("city"), info.get("state"), info.get("country")) if p
    )
    return {
        "name": info.get("longName") or info.get("shortName"),
        "summary": info.get("longBusinessSummary"),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "employees": _f(info.get("fullTimeEmployees")),
        "headquarters": hq or None,
        "address": info.get("address1"),
        "website": info.get("website"),
        "officers": officers,
    }


LIVE_GATE_CODES = ("D1", "D2", "D3", "G4", "G6")
MARKET_FEEDS = ("google_market", "marketwatch", "cnbc")


def _fetch_gates(ticker: str) -> dict:
    """Live values for the vendor-fed policy checks, using the committed screen's own math."""
    from datetime import date

    from domain.policy_screen import ScreenInputs, data_checks, gates, load_config
    from orchestration.policy_screen import EARNINGS_PARTIAL, _yahoo, _YahooStats

    cfg = load_config()
    x = ScreenInputs(ticker=ticker, as_of=date.today().isoformat())
    errors: list[str] = []
    try:
        # Own stats per request: the pipeline's module-wide breaker is never tripped (or read) here.
        got = _yahoo(ticker, errors, stats=_YahooStats(), backoff=GATES_BACKOFF_S)
    except Exception as e:
        raise LiveError(502, f"Yahoo gate inputs failed for {ticker}: {e}") from e
    # A short earnings record is a note, not a failed section: G6 counts the quarters returned (it
    # can only PASS on 6 beats or FAIL on 3 misses actually seen, else UNKNOWN), and failing here
    # would leave a name with a persistently short history with no gates panel at all.
    notes = [e for e in errors if e.startswith(EARNINGS_PARTIAL)]
    failures = [e for e in errors if e not in notes]
    if failures:
        # A partial answer would be all-UNKNOWN gates cached for hours as if fresh. Fail instead,
        # so the last good cached copy is served (marked stale) or the page shows the error.
        raise LiveError(502, f"Yahoo gate inputs failed for {ticker}: {', '.join(failures)}")
    for k, v in got.items():
        setattr(x, k, v)
    checks = list(data_checks(x, cfg)[0]) + list(gates(x, cfg))
    return {
        "checks": [
            {
                "code": c.code,
                "name": c.name,
                "result": c.result,
                "value": c.value,
                "as_of": c.as_of,
            }
            for c in checks
            if c.code in LIVE_GATE_CODES
        ],
        "notes": notes,
    }


def _fetch_marketnews() -> dict:
    """Headlines from the RSS feeds the news adapter already uses; fetched locally, never committed."""
    import urllib.request
    from email.utils import parsedate_to_datetime
    from xml.etree import ElementTree as ET

    from adapters.rss import RSS_FEEDS

    items: list[dict] = []
    errors: list[str] = []
    for name in MARKET_FEEDS:
        try:
            req = urllib.request.Request(
                RSS_FEEDS[name], headers={"User-Agent": "fintel-live/1.0"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - fixed https feed URLs
                root = ET.fromstring(resp.read())
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}")
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            if not title or not link:
                continue
            published = None
            try:
                published = parsedate_to_datetime(it.findtext("pubDate") or "").isoformat()
            except (TypeError, ValueError):
                pass
            items.append(
                {
                    "title": title,
                    "publisher": (it.findtext("source") or name).strip(),
                    "link": link,
                    "publishedAt": published,
                }
            )
    if not items:
        raise LiveError(502, f"No market headlines ({'; '.join(errors) or 'feeds empty'})")
    items.sort(key=lambda i: i["publishedAt"] or "", reverse=True)
    return {"items": items[:80], "errors": errors}


def load_universe() -> dict[str, dict]:
    """Ticker -> static metadata (sector) for the heatmap, from the committed universe.

    Index names carry a Wikipedia GICS sector bucket. For the rest, the sector comes from
    the local sector cache, which the profile route fills (never committed).
    """
    try:
        tickers = json.loads(UNIVERSE_JSON.read_text()).get("tickers") or []
    except (OSError, ValueError) as e:
        raise LiveError(503, f"No ticker universe: {UNIVERSE_JSON} unreadable ({e})") from e
    if not tickers:
        raise LiveError(503, f"No ticker universe: {UNIVERSE_JSON} has no tickers")
    local = _read_local_sectors()
    return {
        t["ticker"]: {"sector": t.get("sector") or local.get(t["ticker"])}
        for t in tickers
    }


def _read_local_sectors() -> dict[str, str]:
    try:
        return json.loads(LOCAL_SECTORS.read_text())
    except (OSError, ValueError):
        return {}


def _remember_sector(ticker: str, yahoo_sector: str | None) -> None:
    """Cache a live-fetched sector bucket under data/local (gitignored)."""
    bucket = map_sector(yahoo_sector)
    if not bucket:
        return
    known = _read_local_sectors()
    if known.get(ticker) == bucket:
        return
    known[ticker] = bucket
    try:
        LOCAL_SECTORS.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_SECTORS.write_text(json.dumps(known, indent=1, sort_keys=True))
    except OSError as e:
        logger.warning("could not write %s: %s", LOCAL_SECTORS, e)


def _read_caps(tickers: list[str]) -> dict[str, float]:
    """Cached market caps of any age (instant, no network)."""
    try:
        cache = json.loads(LOCAL_CAPS.read_text())
    except (OSError, ValueError):
        return {}
    return {t: cache[t][1] for t in tickers if t in cache}


def _live_caps(tickers: list[str], now: float | None = None) -> dict[str, float]:
    """Market caps via yfinance fast_info, cached under data/local for a day (never committed).

    Fetches stale or missing names in parallel inside a fixed time budget; whatever misses the
    budget stays out (the heatmap sizes those tiles by the minimum).
    """
    import time

    now = time.time() if now is None else now
    try:
        cache = json.loads(LOCAL_CAPS.read_text())
    except (OSError, ValueError):
        cache = {}
    todo = sorted(
        (t for t in tickers if now - cache.get(t, [0, 0])[0] > CAPS_TTL),
        key=lambda t: cache.get(t, [0, 0])[0],
    )[:CAPS_MAX_PER_REFILL]

    def one(t: str) -> tuple[str, float | None]:
        try:
            return t, _f(yf.Ticker(_yahoo_symbol(t)).fast_info["marketCap"])
        except Exception:
            return t, None

    if todo:
        pool = ThreadPoolExecutor(max_workers=CAPS_WORKERS, thread_name_prefix="caps")
        futs = [pool.submit(one, t) for t in todo]
        deadline = time.time() + CAPS_BUDGET
        for fut in futs:
            try:
                t, cap = fut.result(timeout=max(0.0, deadline - time.time()))
            except FutureTimeout:
                break
            if cap:
                cache[t] = [now, cap]
        pool.shutdown(wait=False, cancel_futures=True)
        try:
            LOCAL_CAPS.parent.mkdir(parents=True, exist_ok=True)
            LOCAL_CAPS.write_text(json.dumps(cache))
        except OSError as e:
            logger.warning("could not write %s: %s", LOCAL_CAPS, e)
    return {t: cache[t][1] for t in tickers if t in cache}


def _fetch_market_drawdown() -> dict:
    """Rule C market input (config/macro_rules.toml [rule_c]): latest close vs the 52-week high,
    evaluated with the same domain function CI uses."""
    from domain.macro_rules import drawdown_signal, load_config as load_macro_config

    rc = load_macro_config()["rule_c"]
    sym = rc["market_ticker"]
    try:
        hist = yf.Ticker(sym).history(period="1y", auto_adjust=True)["Close"].dropna()
    except Exception as e:
        raise LiveError(502, f"Upstream fetch failed: {type(e).__name__}") from e
    if hist.empty:
        raise LiveError(502, f"No price history for {sym}")
    prices = [(ts.to_pydatetime().replace(tzinfo=None), float(v)) for ts, v in hist.items()]
    sig = drawdown_signal(prices, rc["market_drawdown"], sym)
    last = prices[-1][1]
    cutoff = prices[-1][0].timestamp() - 365 * 86400
    high = max(v for d, v in prices if d.timestamp() >= cutoff)
    return {
        "ticker": sym,
        "drawdownPct": sig.value,
        "fired": sig.fired,
        "thresholdPct": -round(rc["market_drawdown"] * 100, 1),
        "last": round(last, 2),
        "high52w": round(high, 2),
        "closeDate": sig.as_of,
        "source": SOURCE,
        "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _fetch_heatmap(universe: dict[str, dict], caps: dict[str, float] | None = None) -> dict:
    """Batch quotes for the universe. `caps=None` fetches missing caps inline (slow, cold)."""
    syms = {_yahoo_symbol(t): t for t in universe}
    if caps is None:
        caps = _live_caps(list(universe))
    df = yf.download(
        list(syms),
        period="5d",
        interval="1d",
        group_by="ticker",
        threads=True,
        progress=False,
        auto_adjust=True,
        timeout=30,
    )
    if df is None or df.empty:
        raise LiveError(502, "Yahoo batch download returned no data")
    rows = []
    for ysym, ticker in syms.items():
        try:
            sub = df[ysym].dropna(subset=["Close"])
        except KeyError:
            continue
        if len(sub) < 2:
            continue
        last, prev = float(sub["Close"].iloc[-1]), float(sub["Close"].iloc[-2])
        meta = universe[ticker]
        rows.append(
            {
                "ticker": ticker,
                "price": last,
                "change": last - prev,
                "changePct": (last / prev - 1) * 100 if prev else None,
                "volume": _f(sub["Volume"].iloc[-1]),
                "sector": meta.get("sector"),
                "marketCap": caps.get(ticker),
            }
        )
    if len(rows) * 2 < len(syms):
        raise LiveError(
            502,
            f"Yahoo returned quotes for only {len(rows)} of {len(syms)} tickers "
            "(likely rate limited); retrying shortly",
        )
    return {
        "count": len(rows),
        "requested": len(syms),
        "marketCapSource": "Yahoo fast_info (live, cached locally)",
        "capsPending": any(r["marketCap"] is None for r in rows),
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Service: cache + per-key locks + timeouts
# ---------------------------------------------------------------------------


class LiveService:
    """Routes a request to a fetcher through TTL cache and a per-ticker lock.

    yfinance thread-safety is unverified, so every fetch for one ticker is
    serialized behind its own lock (different tickers still run in parallel),
    and the heatmap batch holds one dedicated lock. The cache is re-checked
    inside the lock so concurrent identical requests cost one upstream call.
    """

    def __init__(self, cache: PersistentCache | None = None, max_workers: int = 8):
        self.cache = cache or PersistentCache(CACHE_DB)
        try:
            self.cache.cleanup(keep_stale=STALE_MAX)  # bound the on-disk cache (it never shrank)
        except Exception as e:  # never block start-up on housekeeping
            logger.warning("cache cleanup failed: %s", e)
        self._locks: dict[str, threading.Lock] = {}
        # Private fit results stay in memory only: never the on-disk PersistentCache.
        self._fit_cache: dict[tuple[str, float], tuple[float, dict]] = {}
        self._locks_guard = threading.Lock()
        self._hm_done: threading.Event | None = None
        self._hm_job_lock = threading.Lock()  # a new job waits for the previous one's caps refresh
        self._hm_error: tuple[float, LiveError] | None = None
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="live"
        )

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _ttl(self, section: str, rng: str | None) -> int:
        if section == "quote":
            return QUOTE_TTL_OPEN if market_state() == "REGULAR" else QUOTE_TTL_CLOSED
        if section == "chart":
            return CHART_RANGES[rng or "1y"][2]
        return TTL_SECONDS[section]

    def _cached_or_fetch(
        self, section: str, key: str, ttl: int, fetch: Callable[[], dict], **kw: str
    ) -> dict:
        with self._lock_for(key):
            hit = self.cache.get(f"live:{section}", **kw)
            if hit is not None:
                return {**hit, "cache": "hit"}
            try:
                data = fetch()
            except LiveError as e:
                stale = self.cache.get(f"live:{section}", allow_stale=True, max_stale=STALE_MAX, **kw)
                if stale is not None and e.status >= 500:
                    return {**stale, "cache": "stale", "upstreamError": e.message}
                raise
            except Exception as e:
                logger.exception("live fetch failed: %s %s", section, kw)
                stale = self.cache.get(f"live:{section}", allow_stale=True, max_stale=STALE_MAX, **kw)
                if stale is not None:
                    return {**stale, "cache": "stale", "upstreamError": str(e)}
                raise LiveError(502, f"Upstream fetch failed: {e}") from e
            payload = self._store(section, data, ttl, **kw)
            return {**payload, "cache": "miss"}

    def _store(self, section: str, data: dict, ttl: int, **kw: str) -> dict:
        payload = {
            **_clean(data),
            "source": SOURCE,
            "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.cache.set(f"live:{section}", payload, ttl=timedelta(seconds=ttl), **kw)
        return payload

    def _heatmap_job(self, done: threading.Event) -> None:
        """Quotes first (caps from the local cache, any age), then refresh caps and re-store."""
        with self._hm_job_lock:
            self._heatmap_job_locked(done)

    def _heatmap_job_locked(self, done: threading.Event) -> None:
        ttl = TTL_SECONDS["heatmap"]
        universe: dict[str, dict] = {}
        data: dict = {}
        try:
            universe = load_universe()
            data = _fetch_heatmap(universe, _read_caps(list(universe)))
            self._store("heatmap", data, ttl)
            self._hm_error = None
        except LiveError as e:
            self._hm_error = (_time.monotonic(), e)
        except Exception as e:
            logger.exception("heatmap refresh failed")
            self._hm_error = (_time.monotonic(), LiveError(502, f"Upstream fetch failed: {e}"))
        finally:
            done.set()
        if self._hm_error is not None or not data.get("capsPending"):
            return
        try:
            caps = _live_caps(list(universe))
            for r in data["rows"]:
                r["marketCap"] = caps.get(r["ticker"])
            data["capsPending"] = False
            self._store("heatmap", data, ttl)
        except Exception:
            logger.exception("heatmap market-cap refresh failed")

    def _heatmap(self) -> dict:
        """Never blocks past HEATMAP_WAIT: fresh cache, else stale + background refresh,
        else a `warming` marker the client polls while the first batch lands."""
        hit = self.cache.get("live:heatmap")
        if hit is not None:
            return {**hit, "cache": "hit"}
        with self._locks_guard:
            failed = self._hm_error
            if failed and _time.monotonic() - failed[0] < HEATMAP_RETRY_AFTER:
                stale = self.cache.get("live:heatmap", allow_stale=True, max_stale=STALE_MAX)
                if stale is not None:
                    return {**stale, "cache": "stale", "upstreamError": failed[1].message}
                raise failed[1]
            if self._hm_done is None or self._hm_done.is_set():
                self._hm_done = threading.Event()
                threading.Thread(
                    target=self._heatmap_job, args=(self._hm_done,), name="heatmap", daemon=True
                ).start()
            done = self._hm_done
        stale = self.cache.get("live:heatmap", allow_stale=True, max_stale=STALE_MAX)
        if stale is not None:
            return {**stale, "cache": "stale"}
        if not done.wait(HEATMAP_WAIT):
            return {
                "warming": True,
                "source": SOURCE,
                "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
        fresh = self.cache.get("live:heatmap", allow_stale=True, max_stale=STALE_MAX)
        if fresh is None:
            raise (self._hm_error[1] if self._hm_error else LiveError(502, "Heatmap refresh failed"))
        return {**fresh, "cache": "miss"}

    def _run(self, fn: Callable[[], dict], timeout: float) -> dict:
        fut = self._pool.submit(fn)
        try:
            return fut.result(timeout=timeout)
        except FutureTimeout as e:
            raise LiveError(504, f"Upstream timed out after {timeout:.0f}s") from e

    def _fit(self, ticker: str) -> dict:
        from services.personal_fit import (
            PortfolioNotConfigured,
            compute_fit,
            load_portfolio,
            portfolio_path,
        )

        try:
            path = portfolio_path()
        except PortfolioNotConfigured:
            raise LiveError(404, "no private portfolio configured") from None
        t = validate_ticker(ticker)
        try:
            key = (t, path.stat().st_mtime)  # editing the portfolio invalidates the cache
        except OSError:
            raise LiveError(404, "no private portfolio configured") from None
        with self._lock_for(f"fit:{t}"):
            hit = self._fit_cache.get(key)
            if hit and _time.monotonic() - hit[0] < FIT_TTL_SECONDS:
                return {**hit[1], "cache": "hit"}
            try:
                portfolio = load_portfolio(path)
            except Exception as e:
                # YAML/parse errors quote file lines and values: keep them out of the response
                # AND the log (no traceback, type name only).
                logger.warning("private portfolio failed to load (%s)", type(e).__name__)
                raise LiveError(500, "private portfolio file is invalid") from None
            payload = {
                **_clean(compute_fit(portfolio, t, yf)),
                "source": "Local portfolio + Yahoo weekly returns",
                "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self._fit_cache[key] = (_time.monotonic(), payload)
            return {**payload, "cache": "miss"}

    def get(
        self, section: str, ticker: str | None, query: dict[str, list[str]]
    ) -> dict:
        if section == "fit":
            return self._run(lambda: self._fit(ticker or ""), FIT_TIMEOUT)
        if section == "heatmap":
            return self._heatmap()
        if section == "marketdrawdown":
            return self._run(
                lambda: self._cached_or_fetch(
                    "marketdrawdown", "__marketdrawdown__", TTL_SECONDS["marketdrawdown"], _fetch_market_drawdown
                ),
                REQUEST_TIMEOUT,
            )
        if section == "marketnews":
            return self._run(
                lambda: self._cached_or_fetch(
                    "marketnews", "__marketnews__", TTL_SECONDS["marketnews"], _fetch_marketnews
                ),
                REQUEST_TIMEOUT,
            )
        if section not in SECTIONS:
            raise LiveError(
                404, f"Unknown section {section!r}; expected one of {SECTIONS}"
            )
        t = validate_ticker(ticker or "")
        sym = _yahoo_symbol(t)
        rng: str | None = None
        kw = {"ticker": sym}
        if section == "chart":
            rng = (query.get("range") or ["1y"])[0]
            if rng not in CHART_RANGES:
                raise LiveError(
                    400,
                    f"Invalid range {rng!r}; expected one of {sorted(CHART_RANGES)}",
                )
            kw["range"] = rng
        fetchers: dict[str, Callable[[], dict]] = {
            "quote": lambda: _fetch_quote(sym),
            "chart": lambda: _fetch_chart(sym, rng or "1y"),
            "stats": lambda: _fetch_stats(sym),
            "analysis": lambda: _fetch_analysis(sym),
            "news": lambda: _fetch_news(sym),
            "profile": lambda: _fetch_profile(sym),
            "gates": lambda: _fetch_gates(t),
        }
        result = self._run(
            lambda: self._cached_or_fetch(
                section, f"t:{sym}", self._ttl(section, rng), fetchers[section], **kw
            ),
            REQUEST_TIMEOUT,
        )
        if section == "quote":
            # The cached copy may be minutes old; the session label must reflect now.
            result["marketState"] = market_state()
        return {"ticker": t, **result}


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------


def _make_handler(service: LiveService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "fintel-live"

        def _send(self, status: int, body: dict) -> None:
            raw = json.dumps(body, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _host_ok(self) -> bool:
            # Blocks DNS-rebinding: a browser page on another origin can resolve its own
            # hostname to 127.0.0.1, but its Host header will not be a loopback name.
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return host in ("127.0.0.1", "localhost")

        def do_GET(self) -> None:
            try:
                if not self._host_ok():
                    raise LiveError(403, "Forbidden host")
                url = urlsplit(self.path)
                parts = [p for p in url.path.split("/") if p]
                query = parse_qs(url.query)
                if parts == ["health"]:
                    self._send(200, {"status": "ok", "marketState": market_state()})
                elif parts == ["marketnews"]:
                    self._send(200, service.get("marketnews", None, query))
                elif parts == ["marketdrawdown"]:
                    self._send(200, service.get("marketdrawdown", None, query))
                elif parts == ["heatmap"]:
                    self._send(200, service.get("heatmap", None, query))
                elif len(parts) == 2:
                    self._send(200, service.get(parts[0], parts[1], query))
                else:
                    raise LiveError(404, f"Unknown route {url.path!r}")
            except LiveError as e:
                self._send(e.status, {"error": e.message})
            except Exception:
                logger.exception("unhandled error for %s", self.path)
                self._send(500, {"error": "Internal error"})

        def log_message(self, fmt: str, *args: Any) -> None:
            logger.info("%s %s", self.address_string(), fmt % args)

    return Handler


def create_server(
    port: int | None = None, service: LiveService | None = None
) -> ThreadingHTTPServer:
    """Build the server bound to loopback only. port=0 picks a free port (tests)."""
    if port is None:
        port = int(os.environ.get("FINTEL_LIVE_PORT", DEFAULT_PORT))
    server = ThreadingHTTPServer(
        (BIND_HOST, port), _make_handler(service or LiveService())
    )
    server.daemon_threads = True
    return server


def serve(port: int | None = None) -> int:
    server = create_server(port)
    host, bound = server.server_address[:2]
    print(f"fintel live sidecar on http://{host}:{bound} (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
