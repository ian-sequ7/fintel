"""Stage 1 (pre-stage-2) must not touch Yahoo: it used to make ~1000 per-ticker calls."""

import sys
import types

import pandas as pd

from adapters.universe import StockInfo
from orchestration import policy_screen as ps


class _Boom:
    calls = 0

    def __getattr__(self, name):
        _Boom.calls += 1
        raise AssertionError(f"yfinance.{name} touched in stage 1")


def test_stage1_makes_zero_yahoo_calls(monkeypatch):
    fake = _Boom()
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    import adapters.universe as u

    infos = {t: StockInfo(ticker=t, name=t, sector="x", industry="y") for t in ("AAA", "BBB", "CCC")}

    class _P:
        def get_universe(self):
            return infos

    monkeypatch.setattr(u, "get_universe_provider", lambda: _P())
    from scripts.generate_frontend_data import fetch_universe_stocks

    stocks = fetch_universe_stocks()
    assert set(stocks) == {"AAA", "BBB", "CCC"}
    # stage 1 over these stocks (SEC frames mocked empty): unknown cap + growth -> kept
    from adapters import sec_facts

    monkeypatch.setattr(sec_facts, "frames_revenue_growth", lambda: ({}, "CY2026Q3"))
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {})
    tickers, stats = ps.stage1_from_all_stocks(list(stocks.values()), universe=["DDD"])
    assert sorted(tickers) == ["AAA", "BBB", "CCC", "DDD"]
    assert _Boom.calls == 0


def test_price_falls_back_to_last_close(monkeypatch):
    ps._HISTORY.clear()
    ps.YSTATS.reset()
    ps._HISTORY["AAA"] = [(pd.Timestamp("2026-12-01").to_pydatetime(), 10.0), (pd.Timestamp("2026-12-02").to_pydatetime(), 11.0)]

    class T:
        def __init__(self, t):
            pass

        @property
        def info(self):
            raise RuntimeError("boom")

        @property
        def earnings_estimate(self):
            return None

        def get_earnings_dates(self, limit):
            return None

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=T))
    monkeypatch.setattr(ps, "PACE_S", 0.0)
    out = ps._yahoo("AAA", [], None)
    assert out["price"] == 11.0
