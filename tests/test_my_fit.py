"""My fit (D4/D5/G7): sidecar /fit, per-ticker JSON, and the privacy guarantees around them.

Uses config/portfolio.example.yaml (fake data) and a fake yfinance; no network.
"""

import importlib.util
import json
import random
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from adapters.cache import PersistentCache
from presentation import live_server as ls
from services import personal_fit
from tests._live_fakes import _get

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "config" / "portfolio.example.yaml"
ENV = personal_fit.ENV_VAR


def _walk(seed: int, n: int = 80) -> list[float]:
    rnd = random.Random(seed)
    out, px = [], 100.0
    for _ in range(n):
        px *= 1 + rnd.uniform(-0.04, 0.045)
        out.append(px)
    return out


class FitTicker:
    """NEWC mirrors AAA exactly (correlation 1.0); everything else is independent."""

    SERIES = {"AAA": _walk(1), "NEWC": _walk(1), "BBB": _walk(2), "CCC": _walk(3), "FUNDB": _walk(4)}
    INFO = {"NEWC": {"sector": "Technology", "industry": "Software - Infrastructure"}}

    def __init__(self, sym):
        self.info = self.INFO.get(sym, {})
        self._sym = sym

    def history(self, **_):
        vals = self.SERIES.get(self._sym, _walk(9))
        idx = pd.date_range("2025-01-03", periods=len(vals), freq="W-FRI", tz="America/New_York")
        return pd.DataFrame({"Close": vals}, index=idx)


FAKE_YF = SimpleNamespace(Ticker=FitTicker)


@pytest.fixture
def fit_url(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "yf", FAKE_YF)
    svc = ls.LiveService(cache=PersistentCache(tmp_path / "c.db"))
    server = ls.create_server(0, svc)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_fit_404_without_env(fit_url, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    status, body = _get(f"{fit_url}/fit/NEWC")
    assert status == 404
    assert body == {"error": "no private portfolio configured"}


def test_fit_404_when_env_points_nowhere(fit_url, monkeypatch, tmp_path):
    monkeypatch.setenv(ENV, str(tmp_path / "missing.yaml"))
    status, body = _get(f"{fit_url}/fit/NEWC")
    assert status == 404 and body == {"error": "no private portfolio configured"}


def test_fit_shape_and_results(fit_url, monkeypatch):
    monkeypatch.setenv(ENV, str(EXAMPLE))
    status, body = _get(f"{fit_url}/fit/newc")
    assert status == 200
    assert body["ticker"] == "NEWC" and body["cache"] == "miss"
    for k in ("source", "asOf", "generatedAt", "sector", "industry"):
        assert k in body
    by = {c["code"]: c for c in body["checks"]}
    assert list(by) == ["D4", "D5", "G7"]
    assert by["D4"]["result"] == "REASON NEEDED" and "with AAA" in by["D4"]["detail"]
    assert by["D5"]["result"] == "FAIL"  # two Technology holdings + candidate > max 2
    assert by["G7"]["result"] == "FAIL"  # 25% sleeve + 3% > 15% cap, and theme overlap
    assert "25.0%" in by["G7"]["detail"] and "Example theme" in by["G7"]["detail"]
    assert _get(f"{fit_url}/fit/NEWC")[1]["cache"] == "hit"


def test_fit_payload_has_no_dollar_amounts(fit_url, monkeypatch):
    monkeypatch.setenv(ENV, str(EXAMPLE))
    _, body = _get(f"{fit_url}/fit/NEWC")
    text = json.dumps(body)
    assert "$" not in text
    for amount in ("12000", "8000", "50000", "100000", "12,000", "100,000"):
        assert amount not in text


def test_fit_rejects_bad_ticker(fit_url, monkeypatch):
    monkeypatch.setenv(ENV, str(EXAMPLE))
    assert _get(f"{fit_url}/fit/bad%20t")[0] == 400


def test_fit_invalid_portfolio_does_not_echo_contents(fit_url, monkeypatch, tmp_path):
    bad = tmp_path / "p.yaml"
    bad.write_text("total_value: -1234567\n")
    monkeypatch.setenv(ENV, str(bad))
    status, body = _get(f"{fit_url}/fit/NEWC")
    assert status == 500 and "1234567" not in json.dumps(body)


def test_script_writes_per_ticker_json(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV, str(EXAMPLE))
    monkeypatch.setitem(sys.modules, "yfinance", FAKE_YF)
    spec = importlib.util.spec_from_file_location("pc_script", ROOT / "scripts" / "personal_checks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "project_root", tmp_path)  # printed paths are relative to it
    monkeypatch.setattr(mod, "FIT_DIR", tmp_path / "fit")
    monkeypatch.setattr(mod, "OUT", tmp_path / "personal_checks.json")
    monkeypatch.setattr(sys, "argv", ["personal_checks.py", "--json-per-ticker", "NEWC", "ZZZ"])
    assert mod.main() == 0
    got = json.loads((tmp_path / "fit" / "NEWC.json").read_text())
    assert [c["code"] for c in got["checks"]] == ["D4", "D5", "G7"]
    assert (tmp_path / "fit" / "ZZZ.json").is_file()
    assert "$" not in json.dumps(got)


# --- privacy guards -------------------------------------------------------------------


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def test_no_committed_files_under_private_dirs():
    tracked = _git("ls-files", "data/private", "data/local").stdout.split()
    assert not tracked, f"private/local files are tracked: {tracked}"


@pytest.mark.parametrize("path", ["data/private/fit/X.json", "data/local/anything.json"])
def test_private_dirs_are_gitignored(path):
    assert _git("check-ignore", "-q", path).returncode == 0, f"{path} is not gitignored"


def test_frontend_src_never_references_private_data():
    forbidden = ("data/private", "FINTEL_PRIVATE_PORTFOLIO", "personal_checks", "portfolio.yaml")
    hits = []
    for p in (ROOT / "frontend" / "src").rglob("*"):
        if p.is_file() and p.suffix in {".ts", ".tsx", ".astro", ".js", ".mjs", ".json", ".css"}:
            text = p.read_text(errors="ignore")
            hits += [f"{p.relative_to(ROOT)}: {f}" for f in forbidden if f in text]
    assert not hits, "\n".join(hits)


def test_fit_malformed_yaml_not_echoed_or_logged(fit_url, monkeypatch, tmp_path, caplog):
    # yaml errors are not ValueError and their message quotes the offending line.
    bad = tmp_path / "p.yaml"
    bad.write_text("holdings:\n  - ticker: SECRETTKR\n    value: 7654321\n   bad: [\n")
    monkeypatch.setenv(ENV, str(bad))
    with caplog.at_level("DEBUG"):
        status, body = _get(f"{fit_url}/fit/NEWC")
    assert status == 500 and body == {"error": "private portfolio file is invalid"}
    logged = "\n".join(r.getMessage() + (str(r.exc_info) if r.exc_info else "") for r in caplog.records)
    for secret in ("SECRETTKR", "7654321"):
        assert secret not in logged


@pytest.mark.parametrize("arg", ["../escape", "A/B", "X" * 11])
def test_script_rejects_path_like_tickers(tmp_path, monkeypatch, arg):
    monkeypatch.setenv(ENV, str(EXAMPLE))
    monkeypatch.setitem(sys.modules, "yfinance", FAKE_YF)
    spec = importlib.util.spec_from_file_location("pc_script", ROOT / "scripts" / "personal_checks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "FIT_DIR", tmp_path / "fit")
    monkeypatch.setattr(mod, "OUT", tmp_path / "personal_checks.json")
    monkeypatch.setattr(sys, "argv", ["personal_checks.py", "--json-per-ticker", arg])
    with pytest.raises(SystemExit):
        mod.main()
    assert not (tmp_path / "fit").exists()


_NODE_GATE = """
import { isLoopbackRequest } from %s;
const r = (h) => new Request('http://x/api/live/AAA/fit', { headers: h });
const cases = [
  [r({ host: '127.0.0.1:4321' }), undefined, true],
  [r({ host: 'localhost:4321' }), '127.0.0.1', true],
  [r({ host: '[::1]:4321' }), '::1', true],
  [r({ host: 'localhost:4321', origin: 'http://localhost:4321' }), '::1', true],
  [r({ host: 'evil.example.com:4321' }), '127.0.0.1', false],
  [r({ host: 'localhost.evil.com' }), '127.0.0.1', false],
  [r({ host: '127.0.0.1:4321', origin: 'https://evil.example.com' }), '127.0.0.1', false],
  [r({ host: '127.0.0.1:4321', origin: 'null' }), '127.0.0.1', false],
  [r({ host: '127.0.0.1:4321' }), '192.168.1.20', false],
  [r({}), '127.0.0.1', false],
];
const bad = cases.map(([q, a, want], i) => [i, isLoopbackRequest(q, a), want]).filter(([, g, w]) => g !== w);
if (bad.length) { console.error(JSON.stringify(bad)); process.exit(1); }
"""


def test_astro_fit_gate_rejects_non_loopback(tmp_path):
    node = subprocess.run(["node", "--version"], capture_output=True, text=True)
    if node.returncode != 0 or int(node.stdout.strip().lstrip("v").split(".")[0]) < 23:
        pytest.skip("needs node >= 23 (native TypeScript type stripping)")
    src = ROOT / "frontend" / "src" / "data" / "liveProxy.ts"
    script = tmp_path / "gate.mjs"
    script.write_text(_NODE_GATE % json.dumps(src.as_uri()))
    res = subprocess.run(["node", str(script)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_astro_route_applies_gate_to_fit():
    route = (ROOT / "frontend/src/pages/api/live/[ticker]/[section].ts").read_text()
    assert "isLoopbackRequest(request" in route and "section === 'fit'" in route
