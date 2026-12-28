"""
Per-ticker "My fit" payload (IPS D4 / D5 / G7) from the private portfolio. LOCAL ONLY.

Used by scripts/personal_checks.py (writes data/private/fit/{T}.json, gitignored) and by the
local sidecar (GET /fit/{T}). The payload states results in percentages and relative terms;
dollar amounts from the portfolio are not included. Holdings tickers may appear (D4 names the
most correlated holding), which is why this never reaches the report or anything under frontend/.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from domain.personal_checks import (
    Candidate,
    CheckResult,
    Portfolio,
    d4_overlap,
    d4_peers,
    d5_sector_cap,
    g7_fit,
    parse_portfolio,
    returns_from_prices,
)

ENV_VAR = "FINTEL_PRIVATE_PORTFOLIO"
LABELS = {"D4": "Overlap", "D5": "Sector cap", "G7": "Sleeve fit"}


class PortfolioNotConfigured(Exception):
    """FINTEL_PRIVATE_PORTFOLIO is unset or does not point at a file."""


def portfolio_path() -> Path:
    raw = os.environ.get(ENV_VAR, "").strip()
    if not raw:
        raise PortfolioNotConfigured(f"{ENV_VAR} is not set")
    p = Path(raw).expanduser()
    if not p.is_file():
        raise PortfolioNotConfigured(f"{ENV_VAR} does not point at a file")
    return p


def load_portfolio(path: Path | None = None) -> Portfolio:
    """Parse the private YAML. Raises PortfolioNotConfigured, or ValueError if malformed."""
    import yaml

    p = path or portfolio_path()
    return parse_portfolio(yaml.safe_load(p.read_text()) or {})


def _sym(ticker: str) -> str:
    return ticker.replace(".", "-")  # BRK.B -> BRK-B on Yahoo


def weekly_returns(yf: Any, ticker: str) -> dict[date, float]:
    h = yf.Ticker(_sym(ticker)).history(period="5y", interval="1wk", auto_adjust=True)["Close"].dropna()
    return returns_from_prices({ts.date(): float(v) for ts, v in h.items()})


def candidate_info(yf: Any, ticker: str) -> Candidate:
    try:
        info = yf.Ticker(_sym(ticker)).info or {}
    except Exception:
        info = {}
    return Candidate(ticker, info.get("sector"), info.get("industry"))


def _pct(value: float, total: float) -> str:
    return f"{value / total * 100:.1f}%"


def _d4_detail(p: Portfolio, r: CheckResult) -> str:
    d = r.data
    if "correlations" not in d:
        return r.detail
    top = d["max_with"]
    out = f"max weekly correlation {d['correlations'][top]:.2f} with {top} (limit {p.correlation_limit:.2f})"
    if d["skipped"]:
        out += f"; no usable history for {', '.join(d['skipped'])}"
    return out


def _g7_detail(p: Portfolio, r: CheckResult) -> str:
    d = r.data
    sleeve = _pct(d["stocks_held_value"], p.total_value)
    after = _pct(d["stocks_held_value"] + d["min_add"], p.total_value)
    out = (
        f"single-stock sleeve {sleeve} + {p.min_position_pct:g}% minimum position = {after} "
        f"vs {p.single_stock_cap_pct:g}% cap"
    )
    if d["themes"]:
        out += f"; overlaps held theme: {', '.join(d['themes'])}"
    return out


def _check(code: str, result: str, detail: str) -> dict:
    return {"code": code, "label": LABELS[code], "result": result, "detail": detail}


def compute_fit(
    p: Portfolio, ticker: str, yf: Any, returns_cache: dict[str, dict[date, float]] | None = None
) -> dict:
    """D4/D5/G7 for one ticker. `yf` is the yfinance module (injected so tests can fake it).
    `returns_cache` lets a batch reuse weekly returns across tickers."""
    cache = returns_cache if returns_cache is not None else {}
    t = ticker.upper()
    c = candidate_info(yf, t)
    series: dict[str, dict[date, float]] = {}
    for x in [t, *d4_peers(p, t)]:
        if x not in cache:
            try:
                cache[x] = weekly_returns(yf, x)
            except Exception:
                cache[x] = {}
        series[x] = cache[x]
    d4 = d4_overlap(p, t, series)
    d5 = d5_sector_cap(p, c)
    g7 = g7_fit(p, c)
    return {
        "ticker": t,
        "sector": c.sector,
        "industry": c.industry,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "checks": [
            _check("D4", d4.result, _d4_detail(p, d4)),
            _check("D5", d5.result, d5.detail),
            _check("G7", g7.result, _g7_detail(p, g7)),
        ],
    }
