"""Guard: the public repo must not commit vendor market data (see docs/SPEC-stock-terminal.md)."""

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_KEYS = {
    "priceHistory", "currentPrice", "marketCap", "price", "volume",
    "fundamentals", "regularMarketPrice",
    # common quote / valuation / estimate field names (audit SEC-5)
    "open", "high", "low", "close", "previousClose", "fiftyTwoWeekHigh", "fiftyTwoWeekLow",
    "avgVolume", "averageVolume", "pe", "peRatio", "trailingPE", "forwardPE", "fwdPe", "pegRatio",
    "priceToBook", "beta", "dividendYield", "targetPrice", "targetMeanPrice", "epsEstimate",
    "epsCurrentYear", "epsForward", "shortRatio", "shortPercentOfFloat", "drawdownPct", "high52w",
}
VENDOR_RE = re.compile(r"yahoo|yfinance|finnhub|tiingo", re.I)
POLICY_NULL_CODES = {"D1", "D2", "D3", "G4", "G6"}
# Config that only NAMES sources (no vendor data). Keep this tiny.
ALLOW_VENDOR_STRINGS: set[str] = set()
# Per-file key allowance: {relative path: {key, ...}} for keys that are SEC-derived in that file.
ALLOW_KEYS_IN: dict[str, set[str]] = {}


# Untracked, non-ignored JSON is scanned too: in refresh-data.yml this guard runs before
# `git add`, so a brand-new shard (a ticker that just entered the universe) is not tracked yet.
_UNTRACKED_SKIP = ("frontend/node_modules/", ".venv/", "node_modules/")


def _tracked_json() -> list[str]:
    def _ls(*args: str) -> list[str]:
        out = subprocess.run(
            ["git", "ls-files", *args, "--", "*.json"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout
        return [p for p in out.splitlines() if p and not p.startswith(_UNTRACKED_SKIP)]

    return sorted(set(_ls()) | set(_ls("--others", "--exclude-standard")))


def _walk(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield path, k, None
            yield from _walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, None, node


def _load(rel: str):
    return json.loads((ROOT / rel).read_text())


def _hits_in(rel: str, data) -> list[str]:
    found = []
    allowed = ALLOW_KEYS_IN.get(rel, set())
    for path, key, val in _walk(data):
        if key in FORBIDDEN_KEYS and key not in allowed:
            found.append(f"{rel}: forbidden key {path}/{key}")
        if val is not None and VENDOR_RE.search(val):
            found.append(f"{rel}: vendor string at {path}: {val[:60]!r}")
        if len(found) >= 5:
            break
    return found


def _hits(rel: str) -> list[str]:
    if rel in ALLOW_VENDOR_STRINGS:
        return []
    return _hits_in(rel, _load(rel))


def test_no_vendor_data_in_committed_json():
    files = _tracked_json()
    assert files, "git ls-files returned nothing"
    problems = [h for rel in files for h in _hits(rel)]
    assert not problems, "\n".join(problems[:30])


def test_untracked_json_is_scanned():
    # A generated file not yet `git add`-ed must still be checked (refresh-data.yml guard order).
    probe = ROOT / "frontend" / "public" / "data" / "sec" / "_guard_probe_untracked.json"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text("{}")
    try:
        assert "frontend/public/data/sec/_guard_probe_untracked.json" in _tracked_json()
    finally:
        probe.unlink()


@pytest.mark.parametrize(
    "payload", [{"currentPrice": 1}, {"meta": {"note": "Source: Yahoo"}}], ids=["key", "string"]
)
def test_checker_flags_injected_leaks(tmp_path, payload):
    f = tmp_path / "leak.json"
    f.write_text(json.dumps(payload))
    assert _hits_in("leak.json", json.loads(f.read_text()))


@pytest.fixture(scope="module")
def report():
    return _load("frontend/src/data/report.json")


def test_policy_rows_have_no_live_values(report):
    rows = report["policyScreen"]["rows"]
    assert rows
    for row in rows:
        for k in ("sector", "marketCap", "rankScore"):
            assert k not in row, (row.get("ticker"), k)
        metrics = row.get("rankMetrics") or {}
        for k in ("fwd_pe", "fcf_yield_%", "maxdd_10y_%"):
            assert k not in metrics, (row.get("ticker"), k)
        for c in row.get("checks", []):
            if c["code"] in POLICY_NULL_CODES:
                assert c["value"] is None, (row.get("ticker"), c["code"])


def test_macro_rule_c_market_value_is_null(report):
    sigs = report["macro"]["ruleC"]["signals"]
    market = [s for s in sigs if s.get("key") == "market"]
    assert market and all(s["value"] is None for s in market)


# --- Allowlist (audit SEC-5): report.json may only carry known, vendor-free fields ---------------
# A blocklist cannot see a vendor value under a new key; these sets fail on any unknown key, so a
# new field has to be added here deliberately (and checked against the data policy).
ROW_KEYS = {
    "ticker", "verdict", "reason", "checks", "notes", "errors", "rank", "rankMetrics", "rankSource",
    "rankNotes", "context", "incompleteKind", "incompleteWhy", "dataGaps", "marketDataFailed",
    "secDataFailed", "availablePass", "stale", "staleSince", "growthFlags",
}
CHECK_KEYS = {"code", "name", "result", "value", "source", "as_of", "caveat"}
RANK_METRIC_KEYS = {
    "fcf_conversion", "fcf_margin_avg_%", "opm_avg_%", "opm_min_%", "rev_cagr_5y_%",
    "rev_decline_yrs", "roic_proxy_%", "shares_chg_4y_%",
}
CONTEXT_KEYS = {"asOf", "insiderBuyValue90d", "insiderBuys90d", "insiderSellsS90d", "source", "error"}
SIGNAL_KEYS = {"as_of", "fired", "key", "name", "note", "threshold", "value"}
# Committed check values may only come from SEC filings (or say why SEC data is missing).
VALUE_SOURCE_PREFIXES = ("SEC", "UNVERIFIED", "no fundamentals")


def _allowlist_problems(report: dict) -> list[str]:
    out = []
    for row in report["policyScreen"]["rows"]:
        t = row.get("ticker")
        if extra := set(row) - ROW_KEYS:
            out.append(f"{t}: unexpected row keys {sorted(extra)}")
        if extra := set(row.get("rankMetrics") or {}) - RANK_METRIC_KEYS:
            out.append(f"{t}: unexpected rankMetrics {sorted(extra)}")
        if extra := set(row.get("context") or {}) - CONTEXT_KEYS:
            out.append(f"{t}: unexpected context keys {sorted(extra)}")
        for c in row.get("checks", []):
            if extra := set(c) - CHECK_KEYS:
                out.append(f"{t} {c.get('code')}: unexpected check keys {sorted(extra)}")
            if c.get("value") is not None and not str(c.get("source", "")).startswith(VALUE_SOURCE_PREFIXES):
                out.append(f"{t} {c.get('code')}: value with non-SEC source {c.get('source')!r}")
            if "live" in str(c.get("source", "")).lower() and c.get("value") is not None:
                out.append(f"{t} {c.get('code')}: live-sourced check has a committed value")
    for s in report["macro"]["ruleC"].get("signals", []) + report["macro"]["ruleC"].get("warnings", []):
        if extra := set(s) - SIGNAL_KEYS:
            out.append(f"ruleC {s.get('key')}: unexpected keys {sorted(extra)}")
    return out


def test_report_matches_allowlist(report):
    problems = _allowlist_problems(report)
    assert not problems, "\n".join(problems[:30])


def test_allowlist_catches_vendor_value_under_new_key(report):
    import copy

    bad = copy.deepcopy(report)
    row = bad["policyScreen"]["rows"][0]
    row["fwdPeLive"] = 21.3
    row["checks"][0] = {**row["checks"][0], "value": "PEG 1.2", "source": "live (local sidecar)"}
    probs = _allowlist_problems(bad)
    assert any("fwdPeLive" in p for p in probs) and any("live-sourced" in p or "non-SEC" in p for p in probs)


def test_per_file_key_allowance_is_by_key_not_by_file():
    ALLOW_KEYS_IN["x.json"] = {"close"}
    try:
        hits = _hits_in("x.json", {"close": 1, "currentPrice": 2})
    finally:
        del ALLOW_KEYS_IN["x.json"]
    assert len(hits) == 1 and "currentPrice" in hits[0]
