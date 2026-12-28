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
}
VENDOR_RE = re.compile(r"yahoo|yfinance|finnhub|tiingo", re.I)
POLICY_NULL_CODES = {"D1", "D2", "D3", "G4", "G6"}
# Config that only NAMES sources (no vendor data). Keep this tiny.
ALLOW_VENDOR_STRINGS: set[str] = set()
# Keys that legitimately appear in SEC-derived shards (Form 4 transaction price/shares).
ALLOW_KEYS_IN: set[str] = set()


def _tracked_json() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "*.json"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [p for p in out.splitlines() if p and not p.startswith("frontend/node_modules")]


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
    for path, key, val in _walk(data):
        if key in FORBIDDEN_KEYS:
            found.append(f"{rel}: forbidden key {path}/{key}")
        if val is not None and VENDOR_RE.search(val):
            found.append(f"{rel}: vendor string at {path}: {val[:60]!r}")
        if len(found) >= 5:
            break
    return found


def _hits(rel: str) -> list[str]:
    if rel in ALLOW_VENDOR_STRINGS or rel in ALLOW_KEYS_IN:
        return []
    return _hits_in(rel, _load(rel))


def test_no_vendor_data_in_committed_json():
    files = _tracked_json()
    assert files, "git ls-files returned nothing"
    problems = [h for rel in files for h in _hits(rel)]
    assert not problems, "\n".join(problems[:30])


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
