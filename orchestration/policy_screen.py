"""
Fetch live inputs and run the policy screen (domain/policy_screen.py).

Two stages so ~500 stocks stay affordable:
  1. stage1_from_all_stocks(): cheap, from metrics the pipeline already has (market cap, revenue growth)
  2. run_screen(): SEC XBRL + Yahoo estimates/earnings + optional Tiingo cross-check per survivor

Never raises for a single ticker: failures become UNKNOWN checks, so the
verdict is INCOMPLETE rather than a silent PASS.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from adapters import tiingo
from adapters.sec_facts import get_fundamentals
from domain.policy_screen import ScreenInputs, load_config, screen
from orchestration.growth_flags import attach_growth_flags
from orchestration.insider_context import attach_context
from orchestration.longterm_rank import attach_ranks

log = logging.getLogger(__name__)


SHARD_DIR = Path(__file__).resolve().parent.parent / "frontend" / "public" / "data" / "sec"
SHARD_GROWTH_MAX_AGE_DAYS = 200  # a non-accelerated filer's latest quarter can be ~180 days old
_PRIORITY_INDICES = ("S&P 500", "NASDAQ-100", "Dow")


def _shard_growth(ticker: str, today: date, shard_dir: Path = SHARD_DIR) -> tuple[float | None, float | None]:
    """(y/y revenue growth of the latest quarter, TTM revenue) from the committed SEC shard.

    SEC frames are calendar-aligned, so 52/53-week and non-calendar fiscal years (AVGO, CEG,
    HEI...) are missing from them. The shard holds the company's own quarters. Used only when the
    latest quarter ended within SHARD_GROWTH_MAX_AGE_DAYS and the prior-year quarter is the same
    fiscal quarter (period end 364 +/- 10 days earlier); otherwise growth stays unknown."""
    try:
        q = json.loads((shard_dir / f"{ticker}.json").read_text())["financials"]["quarterly"]
        periods, rev = q["periods"], q["lines"]["revenue"]
    except (OSError, ValueError, KeyError, TypeError):
        return None, None
    known = [(date.fromisoformat(p), v) for p, v in zip(periods, rev) if v is not None]
    if not known:
        return None, None
    end, latest = known[-1]
    ttm = sum(v for _, v in known[-4:]) if len(known) >= 4 and (end - known[-4][0]).days <= 300 else None
    if (today - end).days > SHARD_GROWTH_MAX_AGE_DAYS:
        return None, ttm
    prior = [v for d, v in known if abs((end - d).days - 364) <= 10]
    if not prior or not prior[0] or prior[0] <= 0:
        return None, ttm
    return latest / prior[0] - 1, ttm


def stage1_from_all_stocks(
    all_stocks: list[dict],
    cfg: dict | None = None,
    universe: list[str] | None = None,
    universe_meta: dict[str, dict] | None = None,
    today: date | None = None,
    shard_dir: Path | None = None,
) -> tuple[list[str], dict]:
    """Prefilter the universe with SEC frames growth (calendar quarter), falling back to the
    company's own quarters in its committed SEC shard. Lenient on purpose: a name moves on if
    growth >= the prefilter bar, or growth is unknown.

    `universe` (config/universe.json tickers) adds names allStocks lacks. `universe_meta`
    (ticker -> universe row) supplies index membership and the `primary` share-class flag:
    secondary classes (GOOG, BRK-A, MKC-V...) are not screened separately.

    Admission under max_stage2 is deterministic: known growth first (fastest first), then
    unknown growth by index membership (S&P 500 / NASDAQ-100 / Dow) and SEC TTM revenue size,
    then ticker. Who was dropped, and why, is recorded per ticker in the stats."""
    from adapters.sec_facts import SecError, frames_revenue_growth, ticker_cik_map

    cfg = cfg or load_config()
    today = today or datetime.now(timezone.utc).date()
    shard_dir = shard_dir or SHARD_DIR
    meta = universe_meta or {}
    min_cap = cfg["data"]["min_market_cap"]
    bar = cfg["universe"]["prefilter_min_revenue_growth"]
    try:
        frames, period = frames_revenue_growth()
        cikmap = ticker_cik_map()
    except SecError as e:
        frames, period, cikmap = {}, f"unavailable ({e})", {}
    have = {s.get("ticker") for s in all_stocks}
    extra = [{"ticker": t} for t in dict.fromkeys(universe or []) if t not in have]
    all_stocks = [*all_stocks, *extra]
    keep = []
    stats = {
        "universe": len(all_stocks),
        "universe_extra": len(extra),
        "below_size": 0,
        "below_growth": 0,
        "unknown_growth_kept": 0,
        "growth_from_shards": 0,
        "framesPeriod": period,
        "belowGrowth": [],
        "secondaryClassesSkipped": [],
    }
    for s in all_stocks:
        t, cap = s.get("ticker"), s.get("marketCap")
        if not t:
            continue
        if meta.get(t, {}).get("primary") is False:
            stats["secondaryClassesSkipped"].append(t)
            continue
        if cap is not None and cap < min_cap:
            stats["below_size"] += 1
            continue
        yg = (s.get("fundamentals") or {}).get("revenueGrowth")
        fg = frames.get(cikmap.get(t.upper().replace(".", "-"), -1))
        sg, ttm_rev = _shard_growth(t, today, shard_dir)
        if fg is None and yg is None and sg is not None:
            stats["growth_from_shards"] += 1
        known = [g for g in (yg, fg if fg is not None else sg) if g is not None]
        if not known:
            stats["unknown_growth_kept"] += 1
        elif max(known) < bar:
            stats["below_growth"] += 1
            stats["belowGrowth"].append(t)
            continue
        indices = s.get("indices") or meta.get(t, {}).get("indices") or []
        in_index = any(i in indices for i in _PRIORITY_INDICES)
        keep.append((t, max(known) if known else None, cap or 0, in_index, ttm_rev or 0))
    limit = cfg["universe"]["max_stage2"]
    ranked = sorted(keep, key=lambda r: (r[1] is None, -(r[1] or 0), not r[3], -r[4], -r[2], r[0]))
    admitted, dropped = ranked[:limit], ranked[limit:]
    # Stable output order: largest known cap first, unknown growth last.
    admitted.sort(key=lambda r: (r[1] is None, -r[2], -(r[1] or 0), r[0]))
    tickers = [r[0] for r in admitted]
    stats["stage2"] = len(tickers)
    stats["stage2_dropped_by_cap"] = len(dropped)
    stats["maxStage2"] = limit
    stats["droppedByCap"] = sorted(r[0] for r in dropped)
    stats["droppedByCapUnknownGrowth"] = sorted(r[0] for r in dropped if r[1] is None)
    stats["belowGrowth"].sort()
    stats["secondaryClassesSkipped"].sort()
    return tickers, stats


# --- Yahoo access: pacing, bounded retries, circuit breaker, counters -------------------------
# CI evidence (run 52465763415): Yahoo throttled the runner (fundamentals 489 -> 143 -> 0 over
# three consecutive refreshes) and every per-ticker call failed with YFRateLimitError. The old
# _yahoo() was all-or-nothing and the vendor error text was stripped from the public JSON, so
# the failure was invisible. These helpers make it bounded, partial and countable.
PACE_S = 0.35  # min seconds between per-ticker Yahoo calls
BACKOFF_S = (4, 12, 30)  # waits before retries 1..3 on a rate-limit error (bounded: 46s/call)
BREAKER_AFTER = 6  # consecutive calls that still fail after retries -> stop calling Yahoo
DOWNLOAD_CHUNK = 100
STAGE2_BUDGET_S = 22 * 60  # Yahoo time budget for stage 2; later tickers are skipped (job limit is 60 min)
DEGRADED_FRACTION = 0.20  # more than this share of stage-2 rows with a Yahoo failure = degraded
_sleep = time.sleep
_HISTORY: dict[str, list[tuple[datetime, float]]] = {}


class YahooSkipped(RuntimeError):
    """Raised instead of calling Yahoo once the rate-limit circuit breaker has tripped."""


class _YahooStats:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.calls = 0
        self.ok = 0
        self.failures: Counter[str] = Counter()
        self.first_messages: list[str] = []
        self.retries = 0
        self.consecutive_failures = 0
        self.tripped = False
        self.deadline: float | None = None
        self._last_call = 0.0

    def record_failure(self, label: str, e: Exception) -> None:
        self.failures[type(e).__name__] += 1
        if len(self.first_messages) < 5:
            self.first_messages.append(f"{label}: {type(e).__name__}: {str(e)[:160]}")

    def summary(self) -> str:
        fails = sum(self.failures.values())
        return (
            f"calls={self.calls} ok={self.ok} failed={fails} retries={self.retries} "
            f"breaker_tripped={self.tripped} by_type={dict(self.failures)}"
        )


YSTATS = _YahooStats()


def _say(msg: str) -> None:
    print(f"[policy-screen] {msg}", flush=True)  # CI log only; never committed


def _is_rate_limit(e: Exception) -> bool:
    text = str(e)
    return type(e).__name__ == "YFRateLimitError" or "Too Many Requests" in text or "429" in text


def _yahoo_call(label: str, fn, stats: "_YahooStats | None" = None, backoff: tuple[float, ...] | None = None):
    """One paced Yahoo call with bounded retry/backoff on rate limits. Counts every outcome.

    `stats`/`backoff` default to the pipeline's module-wide YSTATS and BACKOFF_S. The local
    sidecar passes its own per-request stats and short backoffs, so a breaker tripped by one
    request never disables later ones and retries fit its request timeout."""
    st = stats if stats is not None else YSTATS
    waits = BACKOFF_S if backoff is None else backoff
    if st.tripped:
        raise YahooSkipped("Yahoo skipped: rate-limit circuit breaker open")
    if st.deadline is not None and time.monotonic() > st.deadline:
        raise YahooSkipped("Yahoo skipped: stage-2 time budget spent")
    for attempt in range(len(waits) + 1):
        wait = PACE_S - (time.monotonic() - st._last_call)
        if wait > 0:
            _sleep(wait)
        st._last_call = time.monotonic()
        st.calls += 1
        try:
            result = fn()
        except Exception as e:
            st.record_failure(label, e)
            if _is_rate_limit(e) and attempt < len(waits):
                st.retries += 1
                _sleep(waits[attempt])
                continue
            st.consecutive_failures += 1
            if _is_rate_limit(e) and st.consecutive_failures >= BREAKER_AFTER:
                st.tripped = True
                _say(f"WARNING circuit breaker open after {st.consecutive_failures} rate-limited calls; skipping Yahoo for the rest of the run")
            raise
        st.ok += 1
        st.consecutive_failures = 0
        return result
    raise AssertionError("unreachable")


def _download(chunk: list[str]):
    """yf.download swallows rate limits and returns an empty frame; turn that into an error so
    the retry/backoff and the failure counters see it."""
    import yfinance as yf

    df = yf.download(chunk, period="11y", auto_adjust=True, group_by="ticker", progress=False, threads=False)
    if df is None or df.empty:
        errs = getattr(getattr(yf, "shared", None), "_ERRORS", None) or {}
        raise RuntimeError("; ".join(sorted({str(v) for v in errs.values()}))[:200] or "empty download")
    return df


def prefetch_histories(tickers: list[str]) -> int:
    """One yf.download per chunk of 100 tickers instead of one history() call per ticker.
    Fills _HISTORY; tickers that come back empty fall back to per-ticker history() in _yahoo."""
    _HISTORY.clear()
    for i in range(0, len(tickers), DOWNLOAD_CHUNK):
        chunk = tickers[i : i + DOWNLOAD_CHUNK]
        try:
            df = _yahoo_call("download", lambda c=chunk: _download(c))
        except Exception:
            continue
        for t in chunk:
            try:
                close = (df[t]["Close"] if len(chunk) > 1 else df["Close"]).dropna()
            except (KeyError, TypeError):
                continue
            if len(close):
                _HISTORY[t] = [
                    (ts.to_pydatetime().replace(tzinfo=None), float(v)) for ts, v in close.items()
                ]
    return len(_HISTORY)


def _yahoo(
    ticker: str,
    errors: list[str] | None = None,
    known: dict | None = None,
    stats: "_YahooStats | None" = None,
    backoff: tuple[float, ...] | None = None,
) -> dict:
    """Each Yahoo section fails independently: a dead info() no longer costs the history,
    estimates or EPS record. Failures are appended to `errors` as "Yahoo: <section> <Type>"."""
    import yfinance as yf

    errors = errors if errors is not None else []
    known = known or {}
    y = yf.Ticker(ticker)
    out: dict = {}

    def attempt(section: str, fn):
        try:
            return _yahoo_call(section, fn, stats, backoff)
        except Exception as e:
            errors.append(f"Yahoo: {section} {type(e).__name__}")
            return None

    info = attempt("info", lambda: y.info or {})
    if info is not None:
        out["sector"] = info.get("sector")
        out["industry"] = info.get("industry")
        fy_end = info.get("nextFiscalYearEnd")
        if fy_end:
            out["fy_ends_in_days"] = int((fy_end - datetime.now().timestamp()) // 86400)
        out["market_cap"] = info.get("marketCap")
        out["price"] = info.get("currentPrice") or info.get("regularMarketPrice")
    # in-memory S&P batch data fills what info() could not
    for k in ("market_cap", "price", "sector"):
        if out.get(k) is None and known.get(k) is not None:
            out[k] = known[k]

    prices = _HISTORY.get(ticker)
    if prices is None:
        hist = attempt("history", lambda: y.history(period="11y", auto_adjust=True)["Close"].dropna())
        if hist is not None:
            prices = [(ts.to_pydatetime().replace(tzinfo=None), float(v)) for ts, v in hist.items()]
    if prices is not None:
        out["prices"] = prices
        if out.get("price") is None and prices:
            out["price"] = prices[-1][1]  # last close when info() failed

    def estimates():
        ee = y.earnings_estimate
        got = {}
        if ee is not None and "0y" in ee.index:
            got["eps_current_fy"] = float(ee.loc["0y", "avg"])
            got["eps_growth_current_fy"] = float(ee.loc["0y", "growth"])
        if ee is not None and "+1y" in ee.index:
            got["eps_next_fy"] = float(ee.loc["+1y", "avg"])
            got["eps_growth_next_fy"] = float(ee.loc["+1y", "growth"])
        return got

    out.update(attempt("estimates", estimates) or {})

    def surprises():
        ed = y.get_earnings_dates(limit=16)
        if ed is None or not len(ed):
            # An empty frame is a vendor failure, not "no record": raise so it is counted.
            raise RuntimeError("empty earnings history")
        col = next(c for c in ed.columns if "Surprise" in c)
        rep = ed[ed["Reported EPS"].notna()].sort_index(ascending=False)
        return [float(v) / 100 for v in rep[col].dropna().tolist()][:8]

    eps = attempt("earnings", surprises)
    if eps is not None:
        out["eps_surprises"] = eps
        # Fewer than 8 quarters for a name with 2+ years of trading is a partial response (MSFT's
        # G6 was UNKNOWN with 8/8 beats available). A recent IPO's short record is not an error.
        years = (prices[-1][0] - prices[0][0]).days / 365.25 if prices else 0.0
        if len(eps) < 8 and years >= 2.2:
            errors.append(f"{EARNINGS_PARTIAL} ({len(eps)})")
    return out


# Note (not a section failure) for a short earnings record; G6 still counts what was returned.
EARNINGS_PARTIAL = "Yahoo: earnings partial"


# --- SEC access in stage 2: a hung or failing SEC must not run the job into its 60-min timeout
# (report.json is written only after stage 2). Each URL can take ~170 s worst case.
SEC_BREAKER_AFTER = 8  # consecutive SEC request failures -> skip SEC for the rest of the run
SEC_STAGE2_BUDGET_S = 30 * 60


class _SecStats:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.consecutive_failures = 0
        self.failures = 0
        self.tripped = False
        self.deadline: float | None = None


SECSTATS = _SecStats()


def _sec_fundamentals(ticker: str):
    from adapters.sec_facts import Fundamentals

    st = SECSTATS
    if st.tripped:
        return Fundamentals(ticker, None, f"UNVERIFIED: SEC skipped (circuit breaker open after {SEC_BREAKER_AFTER} failed requests)")
    if st.deadline is not None and time.monotonic() > st.deadline:
        return Fundamentals(ticker, None, "UNVERIFIED: SEC skipped (stage-2 SEC time budget spent)")
    f = get_fundamentals(ticker)
    if f.source.startswith("UNVERIFIED: SEC request failed") or f.source.startswith("UNVERIFIED: SEC returned invalid JSON"):
        st.failures += 1
        st.consecutive_failures += 1
        if st.consecutive_failures >= SEC_BREAKER_AFTER:
            st.tripped = True
            _say(f"WARNING SEC circuit breaker open after {st.consecutive_failures} failed requests; skipping SEC for the rest of the run")
    else:
        st.consecutive_failures = 0
    return f


def _gather_inputs(ticker: str, known: dict | None = None) -> tuple[ScreenInputs, list[str]]:
    x = ScreenInputs(ticker=ticker, as_of=datetime.now().date().isoformat())
    errors: list[str] = []
    try:
        for k, v in _yahoo(ticker, errors, known).items():
            setattr(x, k, v)
    except Exception as e:  # defensive: _yahoo isolates its own sections
        errors.append(f"Yahoo: {type(e).__name__}")
    f = _sec_fundamentals(ticker)
    x.fundamentals_source = f.source
    for k in (
        "quarter_end",
        "revenue_q",
        "revenue_q_prior_year",
        "operating_income_q",
        "operating_income_ttm",
        "fcf_q",
        "revenue_ttm",
        "fcf_ttm",
        "sbc_ttm",
        "da_ttm",
        "cash_and_st_investments",
        "debt",
        "debt_includes_finance_leases",
        "operating_income_is_pretax",
        "interest_ttm",
    ):
        setattr(x, k, getattr(f, k))
    x.fundamentals_notes = list(f.notes)
    return x, errors


def _screen_inputs(x: ScreenInputs, errors: list[str], cfg: dict) -> dict:
    r = screen(x, cfg).to_dict()
    r["errors"] = errors
    r["sector"] = x.sector
    r["marketCap"] = x.market_cap
    return r


def _tiingo_check(x: ScreenInputs, errors: list[str]) -> None:
    try:
        x.prices_check = tiingo.daily_adjusted(x.ticker)
    except tiingo.TiingoError as e:
        errors.append(str(e))


def screen_ticker(ticker: str, cfg: dict, cross_check: bool, known: dict | None = None) -> dict:
    """Screen one ticker. The row carries its gathered inputs under "_inputs"
    (ScreenInputs, errors) so run_screen can re-screen without refetching;
    run_screen strips the key before returning."""
    x, errors = _gather_inputs(ticker, known) if known else _gather_inputs(ticker)
    if cross_check and tiingo.available():
        _tiingo_check(x, errors)
    r = _screen_inputs(x, errors, cfg)
    r["_inputs"] = (x, list(errors))
    return r


def yahoo_health(rows: list[dict]) -> dict:
    """Share of rows whose Yahoo inputs failed. `degraded` blocks publishing over good verdicts."""
    failed = sum(any(str(e).startswith("Yahoo:") for e in r.get("errors") or []) for r in rows)
    total = len(rows)
    return {
        "yahooFailures": failed,
        "total": total,
        "degraded": total > 0 and failed / total > DEGRADED_FRACTION,
        "keptPrevious": 0,
    }


def run_screen(
    tickers: list[str],
    cfg: dict | None = None,
    stage1: dict | None = None,
    known: dict[str, dict] | None = None,
) -> dict:
    """Frontend-ready dict. Names that PASS are re-screened with a Tiingo price
    cross-check (up to max_tiingo_cross_checks; Tiingo's free plan is small)."""
    cfg = cfg or load_config()
    n_tiingo = cfg["universe"]["max_tiingo_cross_checks"]
    rows = []
    inputs: dict[str, tuple[ScreenInputs, list[str]]] = {}
    known = known or {}
    started = time.monotonic()
    if YSTATS.deadline is None:
        YSTATS.deadline = started + STAGE2_BUDGET_S
    if SECSTATS.deadline is None:
        SECSTATS.deadline = started + SEC_STAGE2_BUDGET_S
    _say(f"stage 2: {len(tickers)} tickers; stage1={stage1 or {}}")
    for t in tickers:
        try:
            row = screen_ticker(t, cfg, cross_check=False, **({"known": known[t]} if t in known else {}))
            kept = row.pop("_inputs", None)
            if kept is not None:
                inputs[t] = kept
            rows.append(row)
        except Exception as e:  # last-resort guard; keep the pipeline alive
            log.warning("policy screen failed for %s: %s", t, e)
            rows.append(
                {
                    "ticker": t,
                    "verdict": "INCOMPLETE",
                    "reason": f"screen error: {type(e).__name__}",
                    "checks": [],
                    "notes": [],
                    "errors": [str(e)],
                }
            )
    health = yahoo_health(rows)
    _say(f"first pass done in {time.monotonic() - started:.0f}s; {YSTATS.summary()}")
    for m in YSTATS.first_messages:
        _say(f"  first error: {m}")
    if health["degraded"]:
        _say(
            f"WARNING DEGRADED RUN: {health['yahooFailures']}/{health['total']} rows have a Yahoo failure "
            f"(> {DEGRADED_FRACTION:.0%}). Verdicts from this run are NOT trustworthy; the previous screen is kept where possible."
        )
    if tiingo.available():
        passed = [i for i, r in enumerate(rows) if r.get("verdict") == "PASS"][:n_tiingo]
        for i in passed:
            try:
                t = rows[i]["ticker"]
                if t in inputs:  # reuse first-pass inputs; only Tiingo is fetched
                    x, errors = inputs[t]
                    _tiingo_check(x, errors)
                    rows[i] = _screen_inputs(x, errors, cfg)
                else:
                    rows[i] = screen_ticker(t, cfg, cross_check=True)
                    rows[i].pop("_inputs", None)
            except Exception as e:
                rows[i].setdefault("errors", []).append(f"Tiingo re-check failed: {type(e).__name__}")
    # Rank and insider context are add-ons: a failure must never cost the verdicts.
    for step in (attach_ranks, attach_context):
        try:
            step(rows)
        except Exception as e:
            log.warning("policy screen %s failed: %s", step.__name__, type(e).__name__)
    try:  # context only, after verdicts and ranks
        attach_growth_flags(rows, {t: x.industry for t, (x, _) in inputs.items()}, cfg)
    except Exception as e:
        log.warning("policy screen growth flags failed: %s", type(e).__name__)
    order = {"PASS": 0, "INCOMPLETE": 1, "FAIL": 2}
    rows.sort(
        key=lambda r: (
            order.get(r["verdict"], 3),
            r.get("rank", 10**6),
            -(r.get("marketCap") or 0),
        )
    )
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rules": "IPS v0.8 rule 9: D1-D3 data checks, G1-G6 gates. D4, D5, G7 are personal and run locally only.",
        "thresholds": {k: v for k, v in cfg["gates"].items() if not isinstance(v, list)}
        | {k: v for k, v in cfg["data"].items()},
        "stage1": stage1 or {},
        "health": health,
        "counts": {
            v: sum(r["verdict"] == v for r in rows)
            for v in ("PASS", "INCOMPLETE", "FAIL")
        },
        "rows": rows,
    }


def build_policy_screen(
    all_stocks: list[dict],
    universe: list[str] | None = None,
    universe_meta: dict[str, dict] | None = None,
) -> dict:
    """Stage 1 + stage 2 for the pipeline. Never raises."""
    try:
        cfg = load_config()
        tickers, stats = stage1_from_all_stocks(all_stocks, cfg, universe, universe_meta)
        _say(f"stage 1: { {k: v for k, v in stats.items() if not isinstance(v, list)} }")
        known = {
            s["ticker"]: {"market_cap": s.get("marketCap"), "price": s.get("currentPrice"), "sector": s.get("sector")}
            for s in all_stocks
            if s.get("ticker") and (s.get("marketCap") or s.get("currentPrice"))
        }
        YSTATS.reset()
        SECSTATS.reset()
        t0 = time.monotonic()
        YSTATS.deadline = t0 + STAGE2_BUDGET_S
        n_hist = prefetch_histories(tickers)  # network lives here, not in run_screen (pure + testable)
        _say(f"batched history: {n_hist}/{len(tickers)} tickers in {time.monotonic() - t0:.0f}s; {YSTATS.summary()}")
        return run_screen(tickers, cfg, stage1=stats, known=known)
    except Exception as e:
        log.warning("policy screen failed: %s", e)
        return {"generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "error": str(e), "counts": {}, "rows": []}
