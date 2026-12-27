"""Regression tests for the Dec 2026 code-review fixes."""

import pandas as pd

import orchestration.policy_screen as ops
from domain.policy_screen import ScreenInputs
from orchestration.longterm_rank import _fcf_yield_pct


def test_fcf_yield_needs_four_quarters():
    three = pd.Series([10.0, 20.0, 30.0, None], index=pd.to_datetime(["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]))
    assert _fcf_yield_pct(three, 1000.0) is None


def test_fcf_yield_sums_latest_four_quarters():
    s = pd.Series([1.0, 10.0, 20.0, 30.0, 40.0], index=pd.to_datetime(["2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]))
    assert _fcf_yield_pct(s, 1000.0) == 10.0


def test_tiingo_recheck_reuses_first_pass_inputs(monkeypatch):
    calls = {"gather": 0, "tiingo": 0}

    def fake_gather(t):
        calls["gather"] += 1
        return ScreenInputs(ticker=t), []

    def fake_tiingo(x, errors):
        calls["tiingo"] += 1

    class _R:
        def __init__(self, x):
            self.x = x

        def to_dict(self):
            return {"ticker": self.x.ticker, "verdict": "PASS", "reason": "r", "checks": [], "notes": []}

    monkeypatch.setattr(ops, "_gather_inputs", fake_gather)
    monkeypatch.setattr(ops, "_tiingo_check", fake_tiingo)
    monkeypatch.setattr(ops, "screen", lambda x, cfg: _R(x))
    monkeypatch.setattr(ops.tiingo, "available", lambda: True)
    monkeypatch.setattr(ops, "attach_ranks", lambda rows: None)
    monkeypatch.setattr(ops, "attach_context", lambda rows: None)
    out = ops.run_screen(["A", "B"])
    assert calls == {"gather": 2, "tiingo": 2}
    assert all("_inputs" not in r for r in out["rows"])
