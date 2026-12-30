"""Sidecar /gates/{T}, /marketnews and the local sector/cap caches (no network)."""

import io
import json
from types import SimpleNamespace

import pytest

from presentation import live_server as ls
from tests._live_fakes import FakeTicker, _get

RSS = (
    "<rss><channel>"
    "<item><title>Older</title><link>http://a</link><pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate></item>"
    "<item><title>Newer</title><link>http://b</link><pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate>"
    "<source>Wire</source></item>"
    "<item><title></title><link>http://c</link></item>"
    "</channel></rss>"
)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_urlopen(fail_for=()):
    def opener(req, timeout=None):
        if any(f in req.full_url for f in fail_for):
            raise OSError("down")
        return _Resp(RSS.encode())

    return opener


def test_marketnews_sorted_with_partial_feed_failure(svc, monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen(fail_for=("marketwatch",)))
    body = svc.get("marketnews", None, {})
    titles = [i["title"] for i in body["items"]]
    assert titles[0] == "Newer" and "" not in titles
    assert body["items"][0]["publisher"] == "Wire"
    assert body["errors"] == ["marketwatch: OSError"]


def test_marketnews_all_feeds_down_is_502(svc, monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen(fail_for=("http",)))
    with pytest.raises(ls.LiveError) as ei:
        svc.get("marketnews", None, {})
    assert ei.value.status == 502 and "No market headlines" in str(ei.value)


def test_marketnews_route_served(base_url, monkeypatch):
    monkeypatch.setattr(ls, "_fetch_marketnews", lambda: {"items": [], "errors": []})
    status, body = _get(f"{base_url}/marketnews")
    assert status == 200 and body["items"] == []


def test_gates_returns_only_live_codes(base_url, monkeypatch):
    monkeypatch.setattr(
        "orchestration.policy_screen._yahoo", lambda t, *a, **k: {"market_cap": 5e9, "price": 10.0}
    )
    status, body = _get(f"{base_url}/gates/AAPL")
    assert status == 200
    codes = [c["code"] for c in body["checks"]]
    assert codes and set(codes) <= set(ls.LIVE_GATE_CODES)
    d1 = next(c for c in body["checks"] if c["code"] == "D1")
    assert d1["result"] == "FAIL"  # $5B is under the $10B floor


def test_gates_upstream_failure_is_502(base_url, monkeypatch):
    def boom(t, *a, **k):
        raise RuntimeError("nope")

    monkeypatch.setattr("orchestration.policy_screen._yahoo", boom)
    status, body = _get(f"{base_url}/gates/AAPL")
    assert status == 502 and "gate inputs failed" in body["error"]


def test_gates_section_failure_is_502_not_cached_unknown(svc, monkeypatch):
    """CR-4: a Yahoo hiccup used to return 200 with all-UNKNOWN gates, cached 6h as fresh."""
    def partial(t, errors, *a, **k):
        errors.append("Yahoo: info YFRateLimitError")
        return {"price": 10.0}

    monkeypatch.setattr("orchestration.policy_screen._yahoo", partial)
    with pytest.raises(ls.LiveError) as ei:
        svc.get("gates", "AAPL", {})
    assert ei.value.status == 502 and "info" in ei.value.message
    assert svc.cache.get("live:gates", allow_stale=True, ticker="AAPL") is None


def test_gates_earnings_partial_is_a_note_not_a_502(svc, monkeypatch):
    """A short earnings record must not 502 forever: G6 is computed on what came back and cached."""
    def short_history(t, errors, *a, **k):
        errors.append("Yahoo: earnings partial (5)")
        return {"market_cap": 50e9, "price": 10.0, "eps_surprises": [0.01] * 5}

    monkeypatch.setattr("orchestration.policy_screen._yahoo", short_history)
    out = svc.get("gates", "AAPL", {})
    assert out["cache"] == "miss" and out["notes"] == ["Yahoo: earnings partial (5)"]
    g6 = next(c for c in out["checks"] if c["code"] == "G6")
    assert g6["result"] == "UNKNOWN" and "in 5 quarters" in g6["value"]
    assert svc.cache.get("live:gates", ticker="AAPL") is not None


def test_gates_partial_note_with_section_failure_still_502(svc, monkeypatch):
    def both(t, errors, *a, **k):
        errors += ["Yahoo: earnings partial (5)", "Yahoo: info YFRateLimitError"]
        return {}

    monkeypatch.setattr("orchestration.policy_screen._yahoo", both)
    with pytest.raises(ls.LiveError) as ei:
        svc.get("gates", "AAPL", {})
    assert "info" in ei.value.message and "partial" not in ei.value.message


def test_gates_serves_last_good_copy_when_yahoo_fails(svc, monkeypatch):
    monkeypatch.setattr(svc, "_ttl", lambda section, rng: 0)  # stored entries expire at once
    monkeypatch.setattr("orchestration.policy_screen._yahoo", lambda t, *a, **k: {"market_cap": 50e9, "price": 10.0})
    assert svc.get("gates", "AAPL", {})["cache"] == "miss"

    def failing(t, errors, *a, **k):
        errors.append("Yahoo: earnings YFRateLimitError")
        return {}

    monkeypatch.setattr("orchestration.policy_screen._yahoo", failing)
    out = svc.get("gates", "AAPL", {})
    assert out["cache"] == "stale" and "earnings" in out["upstreamError"]
    d1 = next(c for c in out["checks"] if c["code"] == "D1")
    assert d1["result"] != "UNKNOWN"


def test_gates_do_not_use_or_trip_the_pipeline_breaker(svc, monkeypatch):
    from orchestration import policy_screen as ps

    monkeypatch.setattr(ps.YSTATS, "tripped", True)  # pipeline breaker open
    seen = {}

    def fake_yahoo(t, errors, *a, stats=None, backoff=None, **k):
        seen["stats"], seen["backoff"] = stats, backoff
        return {"market_cap": 50e9, "price": 10.0}

    monkeypatch.setattr(ps, "_yahoo", fake_yahoo)
    svc.get("gates", "MSFT", {})
    assert seen["stats"] is not ps.YSTATS and not seen["stats"].tripped
    assert sum(seen["backoff"]) * 4 < ls.REQUEST_TIMEOUT


def test_yahoo_call_uses_given_stats_and_backoff(monkeypatch):
    from orchestration import policy_screen as ps

    st, sleeps = ps._YahooStats(), []
    monkeypatch.setattr(ps, "_sleep", sleeps.append)
    calls = iter([RuntimeError("Too Many Requests"), "ok"])

    def fn():
        v = next(calls)
        if isinstance(v, Exception):
            raise v
        return v

    before = ps.YSTATS.calls
    assert ps._yahoo_call("x", fn, st, (1.0, 3.0)) == "ok"
    assert 1.0 in sleeps and st.retries == 1 and st.calls == 2
    assert ps.YSTATS.calls == before  # the pipeline's counters are untouched


def test_remember_sector_writes_local_cache(tmp_path, monkeypatch):
    path = tmp_path / "local" / "sectors.json"
    monkeypatch.setattr(ls, "LOCAL_SECTORS", path)
    ls._remember_sector("AAA", "Technology")
    bucket = json.loads(path.read_text())["AAA"]
    assert bucket
    ls._remember_sector("BBB", None)  # unmapped: nothing written
    assert set(json.loads(path.read_text())) == {"AAA"}
    ls._remember_sector("AAA", "Technology")  # idempotent
    assert json.loads(path.read_text()) == {"AAA": bucket}


def test_live_caps_cache_hit_and_stale_refetch(tmp_path, monkeypatch):
    path = tmp_path / "local" / "caps.json"
    monkeypatch.setattr(ls, "LOCAL_CAPS", path)
    monkeypatch.setattr(ls, "yf", SimpleNamespace(Ticker=FakeTicker))
    FakeTicker.calls = []
    assert ls._live_caps(["AAA"], now=1e6) == {"AAA": 5e9}
    assert json.loads(path.read_text())["AAA"] == [1e6, 5e9]
    FakeTicker.calls = []
    assert ls._live_caps(["AAA"], now=1e6 + 60) == {"AAA": 5e9}
    assert FakeTicker.calls == []  # fresh: no refetch
    assert ls._live_caps(["AAA"], now=1e6 + ls.CAPS_TTL + 1) == {"AAA": 5e9}
    assert FakeTicker.calls == ["AAA"]


def test_live_caps_missing_cap_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "LOCAL_CAPS", tmp_path / "caps.json")
    monkeypatch.setattr(ls, "yf", SimpleNamespace(Ticker=FakeTicker))
    assert ls._live_caps(["ZZZZ"], now=5.0) == {}
