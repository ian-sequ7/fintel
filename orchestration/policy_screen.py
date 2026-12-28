"""
Fetch live inputs and run the policy screen (domain/policy_screen.py).

Two stages so ~500 stocks stay affordable:
  1. stage1_from_all_stocks(): cheap, from metrics the pipeline already has (market cap, revenue growth)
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


def stage1_from_all_stocks(
    all_stocks: list[dict],
    cfg: dict | None = None,
    universe: list[str] | None = None,
) -> tuple[list[str], dict]:
    """Prefilter the S&P list (the heatmap's allStocks: marketCap + Yahoo revenueGrowth)
    with SEC frames growth as a second opinion. Lenient on purpose: a name moves on if
    EITHER source shows growth >= the prefilter bar, or both are missing.

    `universe` (config/universe.json tickers) adds names allStocks lacks. They have no Yahoo
    cap or growth here (the universe file stores none), so they rely on SEC frames growth and
    compete for the max_stage2 cap on growth alone (see below)."""
    from adapters.sec_facts import SecError, frames_revenue_growth, ticker_cik_map

    cfg = cfg or load_config()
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
    keep, stats = [], {"universe": len(all_stocks), "universe_extra": len(extra), "below_size": 0, "below_growth": 0, "unknown_growth_kept": 0, "framesPeriod": period}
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
    # Admission under the max_stage2 cap is by growth (known first, fastest first, cap breaks ties)
    # so universe-only names, which have no Yahoo cap, are not starved by cap-known names. The
    # admitted set is then ordered largest-known-cap first, unknown-growth last, for stable output.
    limit = cfg["universe"]["max_stage2"]
    admitted = sorted(keep, key=lambda r: (r[1] is None, -(r[1] or 0), -r[2]))[:limit]
    admitted.sort(key=lambda r: (r[1] is None, -r[2], -(r[1] or 0)))
    tickers = [t for t, _, _ in admitted]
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


def _gather_inputs(ticker: str) -> tuple[ScreenInputs, list[str]]:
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


def screen_ticker(ticker: str, cfg: dict, cross_check: bool) -> dict:
    """Screen one ticker. The row carries its gathered inputs under "_inputs"
    (ScreenInputs, errors) so run_screen can re-screen without refetching;
    run_screen strips the key before returning."""
    x, errors = _gather_inputs(ticker)
    if cross_check and tiingo.available():
        _tiingo_check(x, errors)
    r = _screen_inputs(x, errors, cfg)
    r["_inputs"] = (x, list(errors))
    return r


def run_screen(tickers: list[str], cfg: dict | None = None, stage1: dict | None = None) -> dict:
    """Frontend-ready dict. Names that PASS are re-screened with a Tiingo price
    cross-check (up to max_tiingo_cross_checks; Tiingo's free plan is small)."""
    cfg = cfg or load_config()
    n_tiingo = cfg["universe"]["max_tiingo_cross_checks"]
    rows = []
    inputs: dict[str, tuple[ScreenInputs, list[str]]] = {}
    for t in tickers:
        try:
            row = screen_ticker(t, cfg, cross_check=False)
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


def build_policy_screen(all_stocks: list[dict], universe: list[str] | None = None) -> dict:
    """Stage 1 + stage 2 for the pipeline. Never raises."""
    try:
        cfg = load_config()
        tickers, stats = stage1_from_all_stocks(all_stocks, cfg, universe)
        return run_screen(tickers, cfg, stage1=stats)
    except Exception as e:
        log.warning("policy screen failed: %s", e)
        return {"generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "error": str(e), "counts": {}, "rows": []}
