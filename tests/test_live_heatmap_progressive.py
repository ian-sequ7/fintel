"""Heatmap never hangs: quotes use cached caps, caps refresh in the background."""

import json
import threading
from types import SimpleNamespace

import pandas as pd
import pytest

from presentation import live_server as ls


def _df():
    idx = pd.date_range("2026-12-22", periods=2, freq="D")
    cols = pd.MultiIndex.from_product([["AAA"], ["Close", "Volume"]])
    return pd.DataFrame([[10, 5], [11, 6]], index=idx, columns=cols, dtype=float)


@pytest.fixture
def hm(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "LOCAL_CAPS", tmp_path / "caps.json")
    monkeypatch.setattr(ls, "load_universe", lambda: {"AAA": {"sector": "tech"}})
    return svc


def test_quotes_return_before_caps_are_fetched(hm, monkeypatch):
    gate = threading.Event()

    class SlowCapTicker:
        def __init__(self, sym):
            self.fast_info = self

        def __getitem__(self, k):
            gate.wait(5)
            return 7e9

    monkeypatch.setattr(
        ls, "yf", SimpleNamespace(download=lambda *a, **k: _df(), Ticker=SlowCapTicker)
    )
    out = hm.get("heatmap", None, {})
    try:
        assert out["rows"][0]["changePct"] == pytest.approx(10.0)
        assert out["rows"][0]["marketCap"] is None
        assert out["capsPending"] is True
    finally:
        gate.set()


def test_cached_caps_of_any_age_are_used(hm, monkeypatch):
    ls.LOCAL_CAPS.write_text(json.dumps({"AAA": [1.0, 3e9]}))  # ancient
    monkeypatch.setattr(ls, "yf", SimpleNamespace(download=lambda *a, **k: _df()))
    out = hm.get("heatmap", None, {})
    assert out["rows"][0]["marketCap"] == 3e9


def test_cold_slow_batch_answers_warming_then_data(hm, monkeypatch):
    gate = threading.Event()

    def slow(*a, **k):
        gate.wait(5)
        return _df()

    monkeypatch.setattr(ls, "HEATMAP_WAIT", 0.05)
    monkeypatch.setattr(ls, "yf", SimpleNamespace(download=slow))
    assert hm.get("heatmap", None, {})["warming"] is True
    assert hm.get("heatmap", None, {})["warming"] is True  # single flight, still pending
    gate.set()
    monkeypatch.setattr(ls, "HEATMAP_WAIT", 5.0)
    assert hm.get("heatmap", None, {})["rows"][0]["ticker"] == "AAA"


def test_failed_refresh_raises_then_is_not_hammered(hm, monkeypatch):
    calls = []

    def boom(*a, **k):
        calls.append(1)
        return pd.DataFrame()

    monkeypatch.setattr(ls, "yf", SimpleNamespace(download=boom))
    with pytest.raises(ls.LiveError):
        hm.get("heatmap", None, {})
    with pytest.raises(ls.LiveError):
        hm.get("heatmap", None, {})
    assert len(calls) == 1
