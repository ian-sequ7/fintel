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
        "orchestration.policy_screen._yahoo", lambda t: {"market_cap": 5e9, "price": 10.0}
    )
    status, body = _get(f"{base_url}/gates/AAPL")
    assert status == 200
    codes = [c["code"] for c in body["checks"]]
    assert codes and set(codes) <= set(ls.LIVE_GATE_CODES)
    d1 = next(c for c in body["checks"] if c["code"] == "D1")
    assert d1["result"] == "FAIL"  # $5B is under the $10B floor


def test_gates_upstream_failure_is_502(base_url, monkeypatch):
    def boom(t):
        raise RuntimeError("nope")

    monkeypatch.setattr("orchestration.policy_screen._yahoo", boom)
    status, body = _get(f"{base_url}/gates/AAPL")
    assert status == 502 and "gate inputs failed" in body["error"]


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
