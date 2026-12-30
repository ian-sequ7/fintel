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
        # Wait for the background caps refresh to finish while LOCAL_CAPS is still patched.
        with hm._hm_job_lock:
            pass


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


def test_partial_quotes_are_a_502_not_a_cached_result(hm, monkeypatch):
    monkeypatch.setattr(ls, "load_universe", lambda: {"AAA": {}, "BBB": {}, "CCC": {}})
    monkeypatch.setattr(ls, "yf", SimpleNamespace(download=lambda *a, **k: _df()))  # 1 of 3 tickers
    with pytest.raises(ls.LiveError) as e:
        hm.get("heatmap", None, {})
    assert e.value.status == 502
    assert hm.cache.get("live:heatmap") is None


def test_caps_refresh_updates_cached_rows(hm, monkeypatch):
    class Ticker:
        def __init__(self, sym):
            self.fast_info = {"marketCap": 9e9}

    monkeypatch.setattr(ls, "yf", SimpleNamespace(download=lambda *a, **k: _df(), Ticker=Ticker))
    assert hm.get("heatmap", None, {})["capsPending"] is True
    with hm._hm_job_lock:  # job finished when the lock is free again
        pass
    again = hm.get("heatmap", None, {})
    assert again["rows"][0]["marketCap"] == 9e9 and again["capsPending"] is False


def test_cold_caps_refill_is_bounded_and_stalest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "LOCAL_CAPS", tmp_path / "caps.json")
    monkeypatch.setattr(ls, "CAPS_MAX_PER_REFILL", 3)
    ls.LOCAL_CAPS.write_text(json.dumps({"OLD": [1.0, 1e9], "NEW": [5.0, 2e9]}))
    fetched = []

    class T:
        def __init__(self, sym):
            fetched.append(sym)
            self.fast_info = {"marketCap": 5e9}

    monkeypatch.setattr(ls, "yf", SimpleNamespace(Ticker=T))
    ls._live_caps(["A", "B", "NEW", "OLD", "C"], now=10 * ls.CAPS_TTL)
    assert len(fetched) == 3
    assert set(fetched) == {"A", "B", "C"}  # never-fetched first (age 0), then stalest
    assert "NEW" not in fetched
