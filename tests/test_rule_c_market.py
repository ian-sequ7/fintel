"""Rule C market input (VTI): evaluated in CI, published only as fired/status/as_of; the
drawdown % is served live by the sidecar (audit CR-5, F12, owner-approved design)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd

from orchestration import macro_alarm
from orchestration.public_report import public_macro_alarm
from presentation import live_server as ls


def _series(n=400, last=1.0, step=0.0):
    end = datetime(2026, 12, 29)
    return [(end - timedelta(days=n - 1 - i), last + step * i) for i in range(n)]


FRED = {"T10Y3M": _series(800, 0.5), "BAMLH0A0HYM2": _series(800, 3.0), "SAHMREALTIME": _series(800, 0.1), "DGS10": _series(800, 4.0)}


def _prices(drop):
    end = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    out = [(end - timedelta(days=300 - i), 100.0) for i in range(300)]
    out[-1] = (end, 100.0 * (1 - drop))
    return out


def test_ci_evaluates_vti_and_publishes_only_fired_status_date(monkeypatch):
    monkeypatch.setattr(macro_alarm, "_fetch_prices", lambda t: _prices(0.25))
    alarm = macro_alarm.build_macro_alarm(FRED, [])
    market = next(s for s in alarm["signals"] if s["key"] == "market")
    assert market["fired"] is True and market["value"] == -25.0
    assert alarm["status"] == "REVIEW" and "VTI" not in alarm["missing"]
    pub = public_macro_alarm(alarm)
    pm = next(s for s in pub["signals"] if s["key"] == "market")
    assert pm["value"] is None and pm["fired"] is True and pm["as_of"] == market["as_of"]
    assert pub["status"] == "REVIEW"
    assert "-25" not in str(pub)


def test_vti_fetch_failure_keeps_incomplete_with_reason(monkeypatch):
    def boom(t):
        raise RuntimeError("Too Many Requests")

    monkeypatch.setattr(macro_alarm, "_fetch_prices", boom)
    alarm = macro_alarm.build_macro_alarm(FRED, [])
    assert alarm["status"] == "INCOMPLETE" and "VTI" in alarm["missing"]
    assert "Missing input(s): VTI" in alarm["reason"]
    assert any("VTI: price fetch failed" in e for e in alarm["errors"])
    pm = next(s for s in public_macro_alarm(alarm)["signals"] if s["key"] == "market")
    assert pm["value"] is None and pm["as_of"] is None and "not evaluated" in pm["note"]


def test_rule_c_generated_at_is_the_pipeline_clock(monkeypatch):
    # CR-5: the committed block once carried a synthetic '...T00:00:00' timestamp (hand edit).
    monkeypatch.setattr(macro_alarm, "_fetch_prices", lambda t: _prices(0.0))
    alarm = macro_alarm.build_macro_alarm(FRED, [])
    at = datetime.fromisoformat(alarm["generatedAt"])
    assert abs((datetime.now(timezone.utc) - at).total_seconds()) < 60


def test_fetch_prices_goes_through_paced_yahoo_helper(monkeypatch):
    seen = []
    from orchestration import policy_screen as ps

    def fake_call(label, fn):
        seen.append(label)
        return fn()

    idx = pd.date_range("2026-01-02", periods=3, freq="D")
    monkeypatch.setattr(ps, "_yahoo_call", fake_call)
    monkeypatch.setitem(
        __import__("sys").modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda s: SimpleNamespace(history=lambda **k: pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=idx))),
    )
    out = macro_alarm._fetch_prices("VTI")
    assert seen == ["VTI history"] and [v for _, v in out] == [1.0, 2.0, 3.0]


def test_sidecar_market_drawdown_endpoint(svc, monkeypatch):
    idx = pd.date_range(end=pd.Timestamp("2026-12-29"), periods=250, freq="D")
    closes = [300.0] * 249 + [270.0]

    class T:
        def __init__(self, sym):
            assert sym == "VTI"

        def history(self, **k):
            return pd.DataFrame({"Close": closes}, index=idx)

    monkeypatch.setattr(ls, "yf", SimpleNamespace(Ticker=T))
    out = svc.get("marketdrawdown", None, {})
    assert out["ticker"] == "VTI" and out["drawdownPct"] == -10.0 and out["fired"] is False
    assert out["high52w"] == 300.0 and out["last"] == 270.0 and out["thresholdPct"] == -20.0
    assert out["closeDate"] == "2026-12-29" and out["cache"] == "miss"


def test_sidecar_market_drawdown_route(base_url, monkeypatch):
    import json
    import urllib.request

    idx = pd.date_range(end=pd.Timestamp("2026-12-29"), periods=10, freq="D")
    monkeypatch.setattr(
        ls, "yf", SimpleNamespace(Ticker=lambda s: SimpleNamespace(history=lambda **k: pd.DataFrame({"Close": [100.0] * 9 + [75.0]}, index=idx)))
    )
    with urllib.request.urlopen(f"{base_url}/marketdrawdown") as r:
        body = json.loads(r.read())
    assert body["drawdownPct"] == -25.0 and body["fired"] is True
