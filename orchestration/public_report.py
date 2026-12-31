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
G4_PUBLIC_CAVEAT = "PEG only: 'not far above its own 5-yr average' is not checked"
DROP_ROW_KEYS = ("sector", "marketCap", "rankScore")
DROP_RANK_METRICS = ("fwd_pe", "fcf_yield_%", "maxdd_10y_%")
GROWTH_FLAG_NAMES = ("acquired", "cyclicalPeak")
GROWTH_LEG_KEYS = ("leg", "detail", "asOf")


def _clean_strings(items: list) -> list:
    return [s for s in items if not (isinstance(s, str) and VENDOR_RE.search(s))]


MARKET_DATA_UNAVAILABLE = "market data unavailable (see CI log)"
SEC_ONLY_CODES = ("G1", "G2", "G3", "G5")
# An SEC outage (not a foreign filer or missing tag): fundamentals source text from adapters/sec_facts.
SEC_OUTAGE_RE = re.compile(r"SEC request failed|SEC returned invalid JSON|SEC skipped|FINTEL_SEC_CONTACT not set", re.I)
DEGRADED_FRACTION = 0.20


def classify_incomplete(row: dict) -> None:
    """Add neutral, vendor-free fields that explain an INCOMPLETE row to the reader.

    incompleteKind "data": a transient input (market data) is missing this run, will retry.
    incompleteKind "na":   the rule can't be scored for this company (N/A sector, missing SEC facts).
    dataGaps: which live checks lack data. availablePass: no known check fails and the SEC
    gates G1/G2 pass, so only the transient inputs stand between the name and a PASS.
    """
    if row.get("verdict") != "INCOMPLETE":
        return
    checks = row.get("checks", [])
    gaps = [c["code"] for c in checks if c.get("code") in LIVE_CHECK_CODES and c.get("result") == "UNKNOWN"]
    sec_gaps = [c["code"] for c in checks if c.get("code") in SEC_ONLY_CODES and c.get("result") == "UNKNOWN"]
    has_na = any(c.get("result") == "N/A" for c in checks) or "not meaningful for this sector" in (row.get("reason") or "")
    row["dataGaps"] = gaps
    if gaps and not has_na:
        row["incompleteKind"] = "data"
        row["incompleteWhy"] = f"{MARKET_DATA_UNAVAILABLE}: {', '.join(gaps)}. Retried on the next refresh."
    else:
        row["incompleteKind"] = "na"
        if has_na:
            row["incompleteWhy"] = "A gate doesn't apply to this kind of company (bank, insurer, REIT); judge it by hand."
        elif sec_gaps:
            row["incompleteWhy"] = f"SEC filings lack the facts for {', '.join(sec_gaps)} (foreign filer or non-standard statements)."
        else:
            row["incompleteWhy"] = "Not enough data to score this name."
    known = [c for c in checks if c.get("result") in ("PASS", "FAIL")]
    passed = sum(c.get("result") == "PASS" for c in known)
    by = {c.get("code"): c.get("result") for c in checks}
    if (
        row["incompleteKind"] == "data"
        and not any(c.get("result") == "FAIL" for c in checks)
        and by.get("G1") == "PASS"
        and by.get("G2") == "PASS"
    ):
        row["availablePass"] = {"passed": passed, "known": len(known)}


def guard_degraded(public: dict, previous: dict | None) -> dict:
    """Never publish a screen whose verdicts are mostly missing-data artifacts.

    If screen["health"]["degraded"], rows with a Yahoo-input failure are replaced by the previous
    committed row for that ticker (marked stale). If that still leaves 0 PASS while the previous
    screen had some, the whole previous row set is kept. Returns a new dict."""
    out = copy.deepcopy(public)
    health = out.get("health") or {}
    if not health.get("degraded") or not previous or not previous.get("rows"):
        return out
    prev_rows = {r["ticker"]: r for r in previous["rows"]}
    prev_at = previous.get("generatedAt")
    failed = {
        r["ticker"]
        for r in out["rows"]
        if r.get("incompleteKind") == "data" or r.get("marketDataFailed") or r.get("secDataFailed")
    }
    kept = 0
    rows = []
    for r in out["rows"]:
        old = prev_rows.get(r["ticker"])
        if r["ticker"] in failed and old is not None:
            old = copy.deepcopy(old)
            old["stale"] = True
            old["staleSince"] = old.get("staleSince") or prev_at  # keep the date the verdict was really computed
            rows.append(old)
            kept += 1
        else:
            rows.append(r)
    passes = sum(r.get("verdict") == "PASS" for r in rows)
    prev_passes = sum(r.get("verdict") == "PASS" for r in previous["rows"])
    if passes == 0 and prev_passes > 0:
        rows = [
            {**copy.deepcopy(r), "stale": True, "staleSince": r.get("staleSince") or prev_at}
            for r in previous["rows"]
        ]
        kept = len(rows)
    out["rows"] = rows
    out["counts"] = {v: sum(r.get("verdict") == v for r in rows) for v in ("PASS", "INCOMPLETE", "FAIL")}
    out["health"] = {**health, "keptPrevious": kept}
    return out


def guard_failed_screen(public: dict, previous: dict | None) -> dict:
    """A screen that errored out or produced no rows never replaces a previous screen with rows.

    The previous rows are kept, marked stale, under the previous generatedAt (so pages date them
    honestly), with the failure recorded in `error` and health.failed."""
    if (public.get("rows") and not public.get("error")) or not previous or not previous.get("rows"):
        return public
    prev_at = previous.get("generatedAt")
    out = copy.deepcopy(previous)
    out["rows"] = [
        {**r, "stale": True, "staleSince": r.get("staleSince") or prev_at} for r in out["rows"]
    ]
    out["counts"] = {v: sum(r.get("verdict") == v for r in out["rows"]) for v in ("PASS", "INCOMPLETE", "FAIL")}
    out["error"] = public.get("error") or "policy screen produced no rows"
    out["health"] = {**(previous.get("health") or {}), "failed": True, "keptPrevious": len(out["rows"])}
    return out


def _public_growth_flags(flags: dict) -> dict:
    """Flag names, statuses and SEC-derived leg text only; anything else is dropped."""
    out = {"source": "SEC XBRL", "asOf": flags.get("asOf")}
    for name in GROWTH_FLAG_NAMES:
        flag = flags.get(name) or {}
        legs = [
            {k: leg.get(k) for k in GROWTH_LEG_KEYS}
            for leg in flag.get("legs", [])
            if not VENDOR_RE.search(str(leg.get("detail") or ""))
        ]
        out[name] = {"status": flag.get("status", "UNKNOWN")} | ({"legs": legs} if legs else {})
    return out


def public_policy_screen(screen: dict) -> dict:
    out = copy.deepcopy(screen)
    sec_failed = 0
    for row in out.get("rows", []):
        if any(isinstance(e, str) and VENDOR_RE.search(e) for e in row.get("errors") or []):
            row["marketDataFailed"] = True  # neutral flag; the vendor text itself stays out
        if any(SEC_OUTAGE_RE.search(str(c.get("source") or "")) for c in row.get("checks", [])):
            row["secDataFailed"] = True
            sec_failed += 1
        classify_incomplete(row)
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
            if c.get("code") == "G4" and c.get("result") in ("PASS", "FAIL"):
                # Vendor-free: says what the automated G4 does not cover (the value is nulled).
                c["caveat"] = G4_PUBLIC_CAVEAT
        if isinstance(row.get("growthFlags"), dict):
            row["growthFlags"] = _public_growth_flags(row["growthFlags"])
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
    rows = out.get("rows") or []
    if isinstance(out.get("health"), dict):
        out["health"]["secFailures"] = sec_failed
        if rows and sec_failed / len(rows) > DEGRADED_FRACTION:
            out["health"]["degraded"] = True  # an SEC outage is as untrustworthy as a Yahoo one
    return out


def keep_previous_sections(report: dict, previous: dict | None) -> dict:
    """Carry the last good macro indicators, rule C and smart money forward when this run's
    fetch failed (empty), marked stale with the date they were really computed."""
    if not previous:
        return report
    macro, pmacro = report.get("macro") or {}, previous.get("macro") or {}
    if not macro.get("indicators") and pmacro.get("indicators"):
        macro["indicators"] = pmacro["indicators"]
        macro["lastUpdated"] = pmacro.get("lastUpdated")
        macro["stale"] = True
        macro["staleSince"] = pmacro.get("staleSince") or pmacro.get("lastUpdated")
    rc, prc = macro.get("ruleC") or {}, pmacro.get("ruleC") or {}
    if not rc.get("signals") and prc.get("signals"):
        # Not "stale": rule C already has a `stale` list (stale input series).
        macro["ruleC"] = {
            **prc,
            "carriedForward": True,
            "staleSince": prc.get("staleSince") or prc.get("generatedAt"),
            "errors": rc.get("errors") or prc.get("errors") or [],
        }
    sm, psm = report.get("smartMoneyV2") or {}, previous.get("smartMoneyV2") or {}
    if "smartMoneyV2" in report and not sm.get("funds") and psm.get("funds"):
        report["smartMoneyV2"] = {
            **psm,
            "stale": True,
            "staleSince": psm.get("staleSince") or psm.get("generatedAt"),
            "errors": sm.get("errors") or [],
        }
    return report


MARKET_NOTE_EVALUATED = "evaluated in the refresh; the % is shown live on the local site only"
MARKET_NOTE_MISSING = "not evaluated this refresh (price fetch failed); the local site shows it live"


def public_macro_alarm(alarm: dict) -> dict:
    """Keep rule-C state; the VTI drawdown number is shown live, not committed.

    For the market signal only `fired`, `as_of`, `threshold` and the status it feeds are public;
    `value` (a Yahoo-derived drawdown) is always null."""
    out = copy.deepcopy(alarm)
    for sig in out.get("signals", []):
        if sig.get("key") == "market":
            sig["value"] = None
            sig["note"] = MARKET_NOTE_EVALUATED if sig.get("as_of") else MARKET_NOTE_MISSING
    out["errors"] = _clean_strings(out.get("errors", []))
    return out
