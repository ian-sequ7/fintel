"""Strip vendor-derived values from what the public repo commits.

CI computes the policy screen from Yahoo and Tiingo, but only verdicts, ranks, reasons and
SEC-sourced values are committed. Vendor-fed check values are shown live by the local sidecar.
"""

from __future__ import annotations

import copy
import re

VENDOR_RE = re.compile(r"yahoo|yfinance|finnhub|tiingo", re.I)
LIVE_CHECK_CODES = frozenset({"D1", "D2", "D3", "G4", "G6"})
LIVE_SOURCE = "live (local sidecar)"
DROP_ROW_KEYS = ("sector", "marketCap", "rankScore")
DROP_RANK_METRICS = ("fwd_pe", "fcf_yield_%", "maxdd_10y_%")


def _clean_strings(items: list) -> list:
    return [s for s in items if not (isinstance(s, str) and VENDOR_RE.search(s))]


def public_policy_screen(screen: dict) -> dict:
    out = copy.deepcopy(screen)
    for row in out.get("rows", []):
        for k in DROP_ROW_KEYS:
            row.pop(k, None)
        metrics = row.get("rankMetrics")
        if isinstance(metrics, dict):
            for k in DROP_RANK_METRICS:
                metrics.pop(k, None)
        for c in row.get("checks", []):
            if c.get("code") in LIVE_CHECK_CODES:
                c["value"] = None
                c["source"] = LIVE_SOURCE
        ctx = row.get("context")
        if isinstance(ctx, dict) and VENDOR_RE.search(str(ctx.get("source") or "")):
            ctx["source"] = "SEC Form 4"
        for k in ("notes", "errors", "rankNotes"):
            if k in row:
                row[k] = _clean_strings(row[k])
        if VENDOR_RE.search(row.get("reason") or ""):
            row["reason"] = f"verdict {row.get('verdict')}; see checks"
    if isinstance(out.get("error"), str) and VENDOR_RE.search(out["error"]):
        out["error"] = "policy screen failed; see CI log"
    return out


def public_macro_alarm(alarm: dict) -> dict:
    """Keep rule-C state; the VTI drawdown number is shown live, not committed."""
    out = copy.deepcopy(alarm)
    for sig in out.get("signals", []):
        if sig.get("key") == "market":
            sig["value"] = None
            sig["note"] = "drawdown shown live (local sidecar)"
    out["errors"] = _clean_strings(out.get("errors", []))
    return out
