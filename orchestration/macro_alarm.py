"""
Fetch live inputs for the macro alarm (rule C) and evaluate it.

Network lives here; the rules themselves are pure (domain/macro_rules.py).
Never raises: on failure returns a dict with status "UNKNOWN" and the error,
so the data pipeline keeps running.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from domain.macro_rules import evaluate, load_config

log = logging.getLogger(__name__)


def _fetch_fred(series_ids: list[str]) -> tuple[dict, list[str]]:
    from adapters.fred import FredAdapter

    fred = FredAdapter()
    out, errors = {}, []
    for sid in series_ids:
        try:
            out[sid] = fred.get_history(sid)
        except Exception as e:  # keep going; report what failed
            errors.append(f"{sid}: {e}")
    return out, errors


def _fetch_prices(ticker: str) -> list[tuple[datetime, float]]:
    """1y of daily closes for the rule C market signal, through the paced, counted Yahoo helper
    (same retry/backoff and circuit breaker as the policy screen). Used in memory only: the public
    report carries whether the drawdown signal fired, never the price or drawdown value."""
    import yfinance as yf

    from orchestration.policy_screen import _yahoo_call

    def _closes():
        hist = yf.Ticker(ticker).history(period="1y", auto_adjust=True)["Close"].dropna()
        if hist.empty:
            raise RuntimeError("empty price history")
        return hist

    hist = _yahoo_call(f"{ticker} history", _closes)
    return [
        (ts.to_pydatetime().replace(tzinfo=None), float(v)) for ts, v in hist.items()
    ]


def build_macro_alarm(
    series: dict | None = None, errors: list[str] | None = None
) -> dict:
    """Return the frontend-ready macro alarm dict.

    Pass `series`/`errors` to reuse already-fetched FRED history; otherwise
    the rule C series are fetched here.
    """
    try:
        cfg = load_config()
        if series is None:
            ids = sorted({cfg[k]["series"] for k in ("curve", "credit", "labor", "rates")})
            series, errors = _fetch_fred(ids)
        errors = list(errors or [])
        try:
            prices = _fetch_prices(cfg["rule_c"]["market_ticker"])
        except Exception as e:
            # Missing market input -> evaluate() reports INCOMPLETE with "Missing input(s): VTI".
            prices, errors = [], errors + [f"{cfg['rule_c']['market_ticker']}: price fetch failed ({type(e).__name__})"]
        result = evaluate(series, prices, cfg, today=datetime.now()).to_dict()
        result["errors"] = errors
        result["generatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return result
    except Exception as e:
        log.warning("macro alarm failed: %s", e)
        return {
            "status": "UNKNOWN",
            "rule_c_fired": False,
            "signals": [],
            "warnings": [],
            "missing": [],
            "errors": [str(e)],
            "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
