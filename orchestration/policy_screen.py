"""
Fetch live inputs and run the policy screen (domain/policy_screen.py).

Two stages so ~500 stocks stay affordable:
  1. prefilter(): cheap, from metrics the pipeline already has (market cap, Yahoo revenue growth)
  2. run_screen(): SEC XBRL + Yahoo estimates/earnings + optional Tiingo cross-check per survivor

Never raises for a single ticker: failures become UNKNOWN checks, so the
verdict is INCOMPLETE rather than a silent PASS.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from adapters import tiingo
from adapters.sec_facts import get_fundamentals
from domain.policy_screen import ScreenInputs, load_config, screen
from orchestration.insider_context import attach_context
from orchestration.longterm_rank import attach_ranks

log = logging.getLogger(__name__)


def prefilter(metrics: dict, cfg: dict | None = None) -> list[str]:
    """Tickers worth a full screen. `metrics`: ticker -> object/dict with market_cap, revenue_growth.

    revenue_growth may be a fraction (0.18) or a percent (18.0); both are handled.
    Tickers with missing growth are kept (we'd rather check than drop).
    """
    cfg = cfg or load_config()
    min_cap = cfg["data"]["min_market_cap"]
    min_g = cfg["universe"]["prefilter_min_revenue_growth"]
    out = []
    for t, m in metrics.items():
        get = m.get if isinstance(m, dict) else (lambda k, _m=m: getattr(_m, k, None))
        cap, g = get("market_cap"), get("revenue_growth")
        if cap is not None and cap < min_cap:
            continue
        if g is not None:
            frac = g / 100 if abs(g) > 3 else g
            if frac < min_g:
                continue
        out.append(t)

    # Largest first so the stage-2 cap keeps the most liquid names
    def _cap(t):
        m = metrics[t]
        v = (
            m.get("market_cap")
            if isinstance(m, dict)
            else getattr(m, "market_cap", None)
        )
        return v or 0

    return sorted(out, key=_cap, reverse=True)[: cfg["universe"]["max_stage2"]]


def stage1_from_all_stocks(all_stocks: list[dict], cfg: dict | None = None) -> tuple[list[str], dict]:
    """Prefilter the S&P list (the heatmap's allStocks: marketCap + Yahoo revenueGrowth)
    with SEC frames growth as a second opinion. Lenient on purpose: a name moves on if
    EITHER source shows growth >= the prefilter bar, or both are missing."""
    from adapters.sec_facts import SecError, frames_revenue_growth, ticker_cik_map

    cfg = cfg or load_config()
    min_cap = cfg["data"]["min_market_cap"]
    bar = cfg["universe"]["prefilter_min_revenue_growth"]
    try:
        frames, period = frames_revenue_growth()
        cikmap = ticker_cik_map()
    except SecError as e:
        frames, period, cikmap = {}, f"unavailable ({e})", {}
    keep, stats = [], {"universe": len(all_stocks), "below_size": 0, "below_growth": 0, "unknown_growth_kept": 0, "framesPeriod": period}
    for s in all_stocks:
        t, cap = s.get("ticker"), s.get("marketCap")
        if not t:
            continue
        if cap is not None and cap < min_cap:
            stats["below_size"] += 1
            continue
        yg = (s.get("fundamentals") or {}).get("revenueGrowth")
        fg = frames.get(cikmap.get(t.upper().replace(".", "-"), -1))
        known = [g for g in (yg, fg) if g is not None]
        if not known:
            stats["unknown_growth_kept"] += 1
        elif max(known) < bar:
            stats["below_growth"] += 1
            continue
        keep.append((t, max(known) if known else None, cap or 0))
    # known-growth names first (largest first), then unknown-growth names; cap stage 2
    keep.sort(key=lambda r: (r[1] is None, -r[2]))
    tickers = [t for t, _, _ in keep][: cfg["universe"]["max_stage2"]]
    stats["stage2"] = len(tickers)
    stats["stage2_dropped_by_cap"] = max(0, len(keep) - len(tickers))
    return tickers, stats


def _yahoo(ticker: str) -> dict:
    import yfinance as yf

    y = yf.Ticker(ticker)
    out: dict = {}
    info = y.info or {}
    out["sector"] = info.get("sector")
    out["industry"] = info.get("industry")
    fy_end = info.get("nextFiscalYearEnd")
    if fy_end:
        out["fy_ends_in_days"] = int((fy_end - datetime.now().timestamp()) // 86400)
    out["market_cap"] = info.get("marketCap")
    out["price"] = info.get("currentPrice") or info.get("regularMarketPrice")
    hist = y.history(period="11y", auto_adjust=True)["Close"].dropna()
    out["prices"] = [
        (ts.to_pydatetime().replace(tzinfo=None), float(v)) for ts, v in hist.items()
    ]
    try:
        ee = y.earnings_estimate
        if ee is not None and "0y" in ee.index:
            out["eps_current_fy"] = float(ee.loc["0y", "avg"])
            out["eps_growth_current_fy"] = float(ee.loc["0y", "growth"])
        if ee is not None and "+1y" in ee.index:
            out["eps_next_fy"] = float(ee.loc["+1y", "avg"])
            out["eps_growth_next_fy"] = float(ee.loc["+1y", "growth"])
    except Exception as e:
        log.info("%s estimates unavailable: %s", ticker, e)
    try:
        ed = y.get_earnings_dates(limit=16)
        if ed is not None and len(ed):
            col = next(c for c in ed.columns if "Surprise" in c)
            rep = ed[ed["Reported EPS"].notna()].sort_index(ascending=False)
            out["eps_surprises"] = [float(v) / 100 for v in rep[col].dropna().tolist()][
                :8
            ]
    except Exception as e:
        log.info("%s earnings history unavailable: %s", ticker, e)
    return out


def screen_ticker(ticker: str, cfg: dict, cross_check: bool) -> dict:
    x = ScreenInputs(ticker=ticker, as_of=datetime.now().date().isoformat())
    errors: list[str] = []
    try:
        for k, v in _yahoo(ticker).items():
            setattr(x, k, v)
    except Exception as e:
        errors.append(f"Yahoo: {type(e).__name__}")
    f = get_fundamentals(ticker)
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
    ):
        setattr(x, k, getattr(f, k))
    x.fundamentals_notes = list(f.notes)
    if cross_check and tiingo.available():
        try:
            x.prices_check = tiingo.daily_adjusted(ticker)
        except tiingo.TiingoError as e:
            errors.append(str(e))
    r = screen(x, cfg).to_dict()
    r["errors"] = errors
    r["sector"] = x.sector
    r["marketCap"] = x.market_cap
    return r


def run_screen(tickers: list[str], cfg: dict | None = None, stage1: dict | None = None) -> dict:
    """Frontend-ready dict. Names that PASS are re-screened with a Tiingo price
    cross-check (up to max_tiingo_cross_checks; Tiingo's free plan is small)."""
    cfg = cfg or load_config()
    n_tiingo = cfg["universe"]["max_tiingo_cross_checks"]
    rows = []
    for t in tickers:
        try:
            rows.append(screen_ticker(t, cfg, cross_check=False))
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
    if tiingo.available():
        passed = [i for i, r in enumerate(rows) if r.get("verdict") == "PASS"][:n_tiingo]
        for i in passed:
            try:
                rows[i] = screen_ticker(rows[i]["ticker"], cfg, cross_check=True)
            except Exception as e:
                rows[i].setdefault("errors", []).append(f"Tiingo re-check failed: {type(e).__name__}")
    # Rank and insider context are add-ons: a failure must never cost the verdicts.
    for step in (attach_ranks, attach_context):
        try:
            step(rows)
        except Exception as e:
            log.warning("policy screen %s failed: %s", step.__name__, type(e).__name__)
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
        "counts": {
            v: sum(r["verdict"] == v for r in rows)
            for v in ("PASS", "INCOMPLETE", "FAIL")
        },
        "rows": rows,
    }


def build_policy_screen(all_stocks: list[dict]) -> dict:
    """Stage 1 + stage 2 for the pipeline. Never raises."""
    try:
        cfg = load_config()
        tickers, stats = stage1_from_all_stocks(all_stocks, cfg)
        return run_screen(tickers, cfg, stage1=stats)
    except Exception as e:
        log.warning("policy screen failed: %s", e)
        return {"generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "error": str(e), "counts": {}, "rows": []}
