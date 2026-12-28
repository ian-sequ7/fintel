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
