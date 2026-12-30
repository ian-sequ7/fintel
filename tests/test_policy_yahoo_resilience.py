"""Yahoo resilience: retry/backoff, circuit breaker, batching, partial failures,
degradation guard, and the INCOMPLETE split. All yfinance access is mocked."""

import pandas as pd
import pytest

from orchestration import policy_screen as ps
from orchestration.public_report import (
    MARKET_DATA_UNAVAILABLE,
    guard_degraded,
    public_policy_screen,
)


class YFRateLimitError(Exception):
    pass


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ps, "_sleep", sleeps.append)
    monkeypatch.setattr(ps, "PACE_S", 0.0)
    ps.YSTATS.reset()
    ps._HISTORY.clear()
    return sleeps


def test_retry_backoff_then_success(_fast):
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise YFRateLimitError("Too Many Requests")
        return "ok"

    assert ps._yahoo_call("info", flaky) == "ok"
    assert _fast == list(ps.BACKOFF_S[:2])
    assert ps.YSTATS.retries == 2 and ps.YSTATS.ok == 1
    assert ps.YSTATS.failures["YFRateLimitError"] == 2


def test_non_rate_limit_error_is_not_retried(_fast):
    def boom():
        raise ValueError("bad symbol")

    with pytest.raises(ValueError):
        ps._yahoo_call("info", boom)
    assert _fast == [] and ps.YSTATS.calls == 1


def test_circuit_breaker_opens_and_skips():
    def limited():
        raise YFRateLimitError("Too Many Requests")

    for _ in range(ps.BREAKER_AFTER):
        with pytest.raises(YFRateLimitError):
            ps._yahoo_call("info", limited)
    assert ps.YSTATS.tripped
    before = ps.YSTATS.calls
    with pytest.raises(ps.YahooSkipped):
        ps._yahoo_call("info", limited)
    assert ps.YSTATS.calls == before


def _download_frame(tickers):
    idx = pd.date_range("2016-01-01", periods=5, tz="America/New_York")
    cols = pd.MultiIndex.from_product([tickers, ["Close"]])
    return pd.DataFrame(1.0, index=idx, columns=cols)


def test_prefetch_histories_batches_in_chunks(monkeypatch):
    import yfinance as yf

    seen: list[int] = []

    def fake_download(chunk, **kw):
        seen.append(len(chunk))
        assert kw["period"] == "11y"
        return _download_frame(chunk)

    monkeypatch.setattr(yf, "download", fake_download)
    tickers = [f"T{i}" for i in range(150)]
    assert ps.prefetch_histories(tickers) == 150
    assert seen == [100, 50]  # 2 calls instead of 150


class _FakeTicker:
    history_calls = 0

    def __init__(self, t):
        pass

    @property
    def info(self):
        raise YFRateLimitError("Too Many Requests")

    def history(self, **kw):
        _FakeTicker.history_calls += 1
        raise AssertionError("per-ticker history must not run when batched history exists")

    @property
    def earnings_estimate(self):
        return None

    def get_earnings_dates(self, limit):
        return None


def test_yahoo_partial_failure_keeps_other_sections(monkeypatch):
    import yfinance as yf

    monkeypatch.setattr(yf, "Ticker", _FakeTicker)
    monkeypatch.setattr(ps, "BACKOFF_S", ())
    ps._HISTORY["AAA"] = [(pd.Timestamp("2016-01-01").to_pydatetime(), 1.0)]
    errors: list[str] = []
    out = ps._yahoo("AAA", errors, known={"market_cap": 5e10, "price": 9.0})
    # An empty earnings frame is a counted vendor failure (truth-11), not a silent UNKNOWN.
    assert errors == ["Yahoo: info YFRateLimitError", "Yahoo: earnings RuntimeError"]
    assert out["prices"] and out["market_cap"] == 5e10 and out["price"] == 9.0
    assert _FakeTicker.history_calls == 0


def _earnings_ticker(n_reported):
    idx = pd.date_range(end="2026-10-28", periods=n_reported, freq="91D")

    class T(_FakeTicker):
        @property
        def info(self):
            return {}

        def get_earnings_dates(self, limit):
            return pd.DataFrame({"Reported EPS": [1.0] * n_reported, "Surprise(%)": [5.0] * n_reported}, index=idx)

    return T


@pytest.mark.parametrize("n,years,partial", [(5, 11, True), (8, 11, False), (5, 1.5, False)])
def test_partial_earnings_history_is_an_error_unless_recent_ipo(monkeypatch, n, years, partial):
    import yfinance as yf

    monkeypatch.setattr(yf, "Ticker", _earnings_ticker(n))
    start = pd.Timestamp("2026-12-29") - pd.Timedelta(days=int(365.25 * years))
    ps._HISTORY["BBB"] = [(start.to_pydatetime(), 1.0), (pd.Timestamp("2026-12-29").to_pydatetime(), 2.0)]
    errors: list[str] = []
    out = ps._yahoo("BBB", errors)
    assert len(out["eps_surprises"]) == n
    assert (f"Yahoo: earnings partial ({n})" in errors) is partial


def _row(t, verdict="PASS", **kw):
    return {"ticker": t, "verdict": verdict, "reason": "", "checks": [], "notes": [], "errors": [], **kw}


def test_yahoo_health_threshold():
    rows = [_row(f"A{i}", errors=["Yahoo: info YFRateLimitError"] if i < 3 else []) for i in range(10)]
    h = ps.yahoo_health(rows)
    assert (h["yahooFailures"], h["total"], h["degraded"]) == (3, 10, True)
    rows = [_row(f"A{i}", errors=["Yahoo: info X"] if i < 2 else []) for i in range(10)]
    assert not ps.yahoo_health(rows)["degraded"]  # exactly 20% is not "more than"


def _check(code, result):
    return {"code": code, "name": code, "result": result, "value": None, "source": "x"}


def _incomplete(t, unknown=("D1", "D2", "D3", "G4", "G6")):
    codes = ["D1", "D2", "D3", "G1", "G2", "G3", "G4", "G5", "G6"]
    checks = [_check(c, "UNKNOWN" if c in unknown else "PASS") for c in codes]
    return _row(t, "INCOMPLETE", checks=checks, errors=["Yahoo: info YFRateLimitError"])


def test_sanitizer_flags_failure_without_vendor_text():
    out = public_policy_screen({"rows": [_incomplete("AAA")]})["rows"][0]
    assert out["errors"] == [] and out["marketDataFailed"] is True
    assert MARKET_DATA_UNAVAILABLE in out["incompleteWhy"]
    assert "yahoo" not in repr(out).lower()


def test_incomplete_split_and_available_pass():
    data = public_policy_screen({"rows": [_incomplete("AAA")]})["rows"][0]
    assert data["incompleteKind"] == "data" and data["dataGaps"] == ["D1", "D2", "D3", "G4", "G6"]
    assert data["availablePass"] == {"passed": 4, "known": 4}

    bank = _incomplete("BNK", unknown=())
    bank["checks"][5] = _check("G3", "N/A")
    bank["reason"] = "1 optional gate(s) not meaningful for this sector; judge manually"
    bank["errors"] = []
    out = public_policy_screen({"rows": [bank]})["rows"][0]
    assert out["incompleteKind"] == "na" and "availablePass" not in out

    foreign = _incomplete("FOR", unknown=("G1", "G2"))
    foreign["errors"] = []
    out = public_policy_screen({"rows": [foreign]})["rows"][0]
    assert out["incompleteKind"] == "na" and "G1, G2" in out["incompleteWhy"]
    assert "availablePass" not in out

    failing = _incomplete("BAD")
    failing["checks"][3] = _check("G1", "FAIL")
    assert "availablePass" not in public_policy_screen({"rows": [failing]})["rows"][0]


def _screen(rows, degraded):
    return {"generatedAt": "t", "rows": rows, "health": {"degraded": degraded, "yahooFailures": 1, "total": 2, "keptPrevious": 0}}


def test_guard_keeps_previous_rows_when_degraded():
    prev = {"generatedAt": "yesterday", "rows": [_row("AAA", "PASS"), _row("BBB", "PASS")]}
    new = public_policy_screen(_screen([_incomplete("AAA"), _row("BBB", "PASS")], True))
    out = guard_degraded(new, prev)
    by = {r["ticker"]: r for r in out["rows"]}
    assert by["AAA"]["verdict"] == "PASS" and by["AAA"]["stale"] and by["AAA"]["staleSince"] == "yesterday"
    assert "stale" not in by["BBB"]
    assert out["health"]["keptPrevious"] == 1 and out["counts"]["PASS"] == 2


def test_guard_never_publishes_zero_pass_from_missing_data():
    prev = {"generatedAt": "yesterday", "rows": [_row("AAA", "PASS"), _row("BBB", "FAIL")]}
    new = public_policy_screen(_screen([_incomplete("AAA"), _incomplete("BBB")], True))
    out = guard_degraded(new, prev)
    assert out["counts"]["PASS"] == 1 and out["health"]["keptPrevious"] == 2
    assert all(r["stale"] for r in out["rows"])


def test_guard_inactive_when_healthy_or_no_previous():
    new = public_policy_screen(_screen([_incomplete("AAA")], False))
    assert guard_degraded(new, {"rows": [_row("AAA")]})["rows"][0]["verdict"] == "INCOMPLETE"
    degraded = public_policy_screen(_screen([_incomplete("AAA")], True))
    out = guard_degraded(degraded, None)
    assert out["rows"][0]["verdict"] == "INCOMPLETE" and out["health"]["keptPrevious"] == 0


def test_empty_download_is_a_counted_retried_failure(monkeypatch, _fast):
    import yfinance as yf

    calls = {"n": 0}

    def fake_download(chunk, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return pd.DataFrame()  # what yfinance returns when rate limited
        return _download_frame(chunk)

    monkeypatch.setattr(yf, "download", fake_download)
    monkeypatch.setattr(yf.shared, "_ERRORS", {"A": "YFRateLimitError('Too Many Requests')"}, raising=False)
    assert ps.prefetch_histories(["A", "B"]) == 2
    assert calls["n"] == 2 and ps.YSTATS.retries == 1 and ps.YSTATS.failures["RuntimeError"] == 1


def test_time_budget_skips_yahoo(monkeypatch):
    ps.YSTATS.deadline = -1.0  # already past
    with pytest.raises(ps.YahooSkipped):
        ps._yahoo_call("info", lambda: 1)
