"""Live sidecar: endpoint shapes, validation, TTL cache, loopback binding, errors.

yfinance is replaced by a fake; no network.
"""

import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from adapters.cache import PersistentCache
from presentation import live_server as ls


class FakeTicker:
    calls: list[str] = []
    fail = False

    def __init__(self, sym):
        self.sym = sym
        FakeTicker.calls.append(sym)
        if sym == "ZZZZ":
            self.fast_info = {"lastPrice": None, "previousClose": None}
            self.info = {}
            return
        self.fast_info = {
            "lastPrice": 110.0, "previousClose": 100.0, "dayLow": 99.0, "dayHigh": 111.0,
            "yearLow": 80.0, "yearHigh": 120.0, "lastVolume": 1000, "marketCap": 5e9,
            "threeMonthAverageVolume": 900, "currency": "USD",
        }
        self.info = {
            "marketCap": 5e9, "trailingPE": 20.0, "forwardPE": float("nan"), "pegRatio": 1.5,
            "dividendYield": 0.31, "beta": 1.1, "shortPercentOfFloat": 0.0103,
            "exDividendDate": 1794441600, "longName": "Fake Inc", "city": "Palo Alto",
            "state": "CA", "country": "US", "fullTimeEmployees": 100, "website": "https://x",
            "longBusinessSummary": "Makes things.", "sector": "Tech", "industry": "Things",
            "companyOfficers": [{"name": "A B", "title": "CEO", "age": 50, "totalPay": 1}],
        }
        self.calendar = {"Earnings Date": [datetime(2027, 1, 28).date()]}
        self.earnings_estimate = pd.DataFrame(
            {"avg": [1.0, 2.0], "low": [0.9, 1.8], "high": [1.1, 2.2]},
            index=pd.Index(["0q", "+1q"], name="period"),
        )
        self.revenue_estimate = self.earnings_estimate.copy()
        self.recommendations = pd.DataFrame(
            {"strongBuy": [5], "buy": [10], "hold": [3], "sell": [1], "strongSell": [0]},
            index=pd.Index(["0m"], name="x"),
        )
        self.analyst_price_targets = {"current": 110.0, "mean": 130.0, "high": 150.0, "low": 90.0}

    def get_earnings_dates(self, limit=12):
        idx = pd.DatetimeIndex(
            pd.date_range("2024-01-01", periods=12, freq="91D", tz="America/New_York")[::-1]
        )
        eps = [float("nan")] + [1.0 + i * 0.1 for i in range(11)]  # newest is upcoming
        return pd.DataFrame(
            {"EPS Estimate": [1.0] * 12, "Reported EPS": eps, "Surprise(%)": [5.0] * 12},
            index=idx,
        )

    def history(self, period, interval, timeout=None):
        if FakeTicker.fail:
            raise RuntimeError("boom")
        idx = pd.date_range("2026-12-01", periods=3, freq="D", tz="America/New_York")
        return pd.DataFrame(
            {"Open": [1, 2, 3.0], "High": [2, 3, 4.0], "Low": [0.5, 1, 2.0],
             "Close": [1.5, 2.5, float("nan")], "Volume": [10, 20, 30]},
            index=idx,
        )


@pytest.fixture
def svc(tmp_path, monkeypatch):
    FakeTicker.calls = []
    FakeTicker.fail = False
    fake_yf = SimpleNamespace(
        Ticker=FakeTicker,
        Search=lambda sym, news_count=15: SimpleNamespace(
            news=[{"title": "T", "publisher": "P", "link": "http://l", "providerPublishTime": 1798324502}]
        ),
    )
    monkeypatch.setattr(ls, "yf", fake_yf)
    return ls.LiveService(cache=PersistentCache(tmp_path / "c.db"))


@pytest.fixture
def base_url(svc):
    server = ls.create_server(0, svc)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_binds_loopback_only(svc):
    server = ls.create_server(0, svc)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_quote_shape(base_url):
    status, body = _get(f"{base_url}/quote/aapl")
    assert status == 200
    assert body["ticker"] == "AAPL"
    assert body["price"] == 110.0 and body["change"] == pytest.approx(10.0)
    assert body["changePct"] == pytest.approx(10.0)
    for k in ("dayLow", "dayHigh", "yearLow", "yearHigh", "volume", "avgVolume", "marketCap",
              "marketState", "source", "asOf", "cache"):
        assert k in body
    assert body["cache"] == "miss"


def test_chart_shape_and_nan_bar_dropped(base_url):
    status, body = _get(f"{base_url}/chart/AAPL?range=6mo")
    assert status == 200
    assert body["interval"] == "1d" and body["intraday"] is False
    assert [b["time"] for b in body["bars"]] == ["2026-12-01", "2026-12-02"]
    _, intraday = _get(f"{base_url}/chart/AAPL?range=1d")
    assert intraday["intraday"] is True and isinstance(intraday["bars"][0]["time"], int)


def test_stats_shape_nan_is_null(base_url):
    status, body = _get(f"{base_url}/stats/AAPL")
    assert status == 200
    assert body["forwardPE"] is None  # NaN must not leak into JSON
    assert body["pegRatio"] == 1.5
    assert body["dividendYieldPct"] == 0.31
    assert body["shortPercentOfFloatPct"] == pytest.approx(1.03)
    assert body["nextEarningsDate"] == "2027-01-28"
    assert body["exDividendDate"] == "2026-11-12"


def test_analysis_returns_last_8_reported_surprises(base_url):
    status, body = _get(f"{base_url}/analysis/AAPL")
    assert status == 200
    assert len(body["surprises"]) == 8
    dates = [s["date"] for s in body["surprises"]]
    assert dates == sorted(dates, reverse=True)
    assert all(s["epsActual"] is not None for s in body["surprises"])
    assert [r["period"] for r in body["earningsEstimate"]] == ["0q", "+1q"]
    assert body["recommendationTrend"][0]["strongBuy"] == 5
    assert body["priceTargets"]["mean"] == 130.0


def test_news_and_profile(base_url):
    _, news = _get(f"{base_url}/news/AAPL")
    assert news["items"][0]["title"] == "T"
    assert news["items"][0]["publishedAt"].startswith("2026-")
    _, prof = _get(f"{base_url}/profile/AAPL")
    assert prof["headquarters"] == "Palo Alto, CA, US"
    assert prof["officers"][0]["title"] == "CEO"


@pytest.mark.parametrize("bad", ["bad$", "TOOLONGTICKER1", "a%20b", "..%2F"])
def test_invalid_ticker_400(base_url, bad):
    status, body = _get(f"{base_url}/quote/{bad}")
    assert status == 400 and "error" in body


def test_brk_b_variants(base_url):
    assert _get(f"{base_url}/quote/BRK-B")[0] == 200
    assert _get(f"{base_url}/quote/BRK.B")[0] == 200
    assert set(FakeTicker.calls) == {"BRK-B"}  # dot normalized, second call cached


def test_unknown_section_route_and_range(base_url):
    assert _get(f"{base_url}/nope/AAPL")[0] == 404
    assert _get(f"{base_url}/")[0] == 404
    status, body = _get(f"{base_url}/chart/AAPL?range=2y")
    assert status == 400 and "range" in body["error"]


def test_unknown_ticker_404_json(base_url):
    status, body = _get(f"{base_url}/quote/ZZZZ")
    assert status == 404 and "No quote data" in body["error"]


def test_foreign_host_header_rejected(base_url):
    status, body = _get(f"{base_url}/quote/AAPL", headers={"Host": "evil.example.com"})
    assert status == 403


def test_cache_hit_within_ttl_then_refetch_after_expiry(svc, monkeypatch):
    first = svc.get("stats", "AAPL", {})
    second = svc.get("stats", "AAPL", {})
    assert (first["cache"], second["cache"]) == ("miss", "hit")
    assert len(FakeTicker.calls) == 1
    assert second["asOf"] == first["asOf"]
    monkeypatch.setitem(ls.TTL_SECONDS, "stats", -1)  # already expired when stored
    svc.cache.invalidate()
    svc.get("stats", "AAPL", {})
    svc.get("stats", "AAPL", {})
    assert len(FakeTicker.calls) == 3


def test_quote_ttl_depends_on_session(svc, monkeypatch):
    monkeypatch.setattr(ls, "market_state", lambda now=None: "REGULAR")
    assert svc._ttl("quote", None) == ls.QUOTE_TTL_OPEN == 15
    monkeypatch.setattr(ls, "market_state", lambda now=None: "CLOSED")
    assert svc._ttl("quote", None) == ls.QUOTE_TTL_CLOSED
    assert svc._ttl("analysis", None) == 12 * 3600
    assert svc._ttl("profile", None) == 7 * 86400
    assert svc._ttl("chart", "1d") == 60


def test_upstream_failure_serves_stale_then_502(svc):
    svc.get("chart", "AAPL", {"range": ["1y"]})
    svc.cache.set("live:chart", svc.cache.get("live:chart", ticker="AAPL", range="1y"),
                  ttl=pd.Timedelta(seconds=-5).to_pytimedelta(), ticker="AAPL", range="1y")
    FakeTicker.fail = True
    stale = svc.get("chart", "AAPL", {"range": ["1y"]})
    assert stale["cache"] == "stale" and "boom" in stale["upstreamError"]
    with pytest.raises(ls.LiveError) as ei:  # no cache for this range
        svc.get("chart", "AAPL", {"range": ["5y"]})
    assert ei.value.status == 502


def test_per_ticker_fetches_are_serialized(svc, monkeypatch):
    active, peak = 0, 0
    guard = threading.Lock()

    def slow(sym):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        threading.Event().wait(0.05)
        with guard:
            active -= 1
        return {"x": 1}

    monkeypatch.setattr(ls, "_fetch_profile", slow)
    monkeypatch.setitem(ls.TTL_SECONDS, "profile", 0)
    threads = [threading.Thread(target=svc.get, args=("profile", "AAPL", {})) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert peak == 1


def test_timeout_maps_to_504(svc, monkeypatch):
    monkeypatch.setattr(ls, "REQUEST_TIMEOUT", 0.05)
    monkeypatch.setattr(ls, "_fetch_profile", lambda sym: threading.Event().wait(0.5))
    with pytest.raises(ls.LiveError) as ei:
        svc.get("profile", "AAPL", {})
    assert ei.value.status == 504


def test_heatmap_batch(svc, monkeypatch):
    idx = pd.date_range("2026-12-22", periods=2, freq="D")
    cols = pd.MultiIndex.from_product([["AAA", "BRK-B"], ["Close", "Volume"]])
    df = pd.DataFrame([[10, 5, 20, 7], [11, 6, 19, 8]], index=idx, columns=cols, dtype=float)
    calls = []
    monkeypatch.setattr(
        ls, "yf", SimpleNamespace(download=lambda syms, **kw: calls.append((syms, kw)) or df)
    )
    monkeypatch.setattr(
        ls, "load_universe",
        lambda: {"AAA": {"sector": "tech", "marketCap": 1}, "BRK.B": {"sector": "fin", "marketCap": 2}},
    )
    out = svc.get("heatmap", None, {})
    assert len(calls) == 1 and sorted(calls[0][0]) == ["AAA", "BRK-B"]  # one batch call
    rows = {r["ticker"]: r for r in out["rows"]}
    assert rows["AAA"]["changePct"] == pytest.approx(10.0)
    assert rows["BRK.B"]["price"] == 19.0 and rows["BRK.B"]["sector"] == "fin"
    assert out["source"] and out["asOf"]
    svc.get("heatmap", None, {})
    assert len(calls) == 1  # 5-minute TTL cache


def test_market_state_clock():
    ny = ls._NY
    assert ls.market_state(datetime(2026, 12, 23, 10, 0, tzinfo=ny)) == "REGULAR"
    assert ls.market_state(datetime(2026, 12, 23, 8, 0, tzinfo=ny)) == "PRE"
    assert ls.market_state(datetime(2026, 12, 23, 17, 0, tzinfo=ny)) == "POST"
    assert ls.market_state(datetime(2026, 12, 23, 22, 0, tzinfo=ny)) == "CLOSED"
    assert ls.market_state(datetime(2026, 12, 26, 11, 0, tzinfo=ny)) == "CLOSED"  # Saturday
    assert ls.market_state(datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)) == "REGULAR"  # 10:00 NY


def test_concurrent_identical_requests_cost_one_upstream_call(svc, monkeypatch):
    """Double-checked locking: waiters re-read the cache after acquiring the lock."""
    calls = []

    def slow(sym):
        calls.append(sym)
        threading.Event().wait(0.1)
        return {"x": 1}

    monkeypatch.setattr(ls, "_fetch_profile", slow)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(svc.get("profile", "AAPL", {})))
        for _ in range(5)
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(calls) == 1
    assert sorted(r["cache"] for r in results) == ["hit"] * 4 + ["miss"]


@pytest.mark.parametrize(
    "host,ok",
    [
        ("localhost", True),
        ("127.0.0.1:8765", True),
        ("127.0.0.1.evil.com", False),
        ("evil.com:127.0.0.1", False),
        ("localhost.evil.com", False),
    ],
)
def test_host_header_variants(base_url, host, ok):
    status, _ = _get(f"{base_url}/health", headers={"Host": host})
    assert (status == 200) is ok


def test_ticker_trailing_newline_rejected():
    with pytest.raises(ls.LiveError):
        ls.validate_ticker("AAPL\n")


def test_cached_quote_market_state_is_recomputed(svc, monkeypatch):
    monkeypatch.setattr(ls, "market_state", lambda now=None: "CLOSED")
    assert svc.get("quote", "AAPL", {})["marketState"] == "CLOSED"
    monkeypatch.setattr(ls, "market_state", lambda now=None: "REGULAR")
    hit = svc.get("quote", "AAPL", {})
    assert hit["cache"] == "hit" and hit["marketState"] == "REGULAR"


def test_error_body_has_no_traceback(svc, base_url, monkeypatch):
    monkeypatch.setattr(ls, "_fetch_profile", lambda s: 1 / 0)
    status, body = _get(f"{base_url}/profile/AAPL")
    assert status == 502
    assert "Traceback" not in json.dumps(body) and "File \"" not in json.dumps(body)
