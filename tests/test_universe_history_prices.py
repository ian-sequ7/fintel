"""Tiingo fetcher: symbol cap, hourly pacing, resume, bad series. No network."""

import json

import pytest

from universe_history import prices

WANTED = [
    (s, "2000-01-03", "2019-11-20", 2012, 2018) for s in ("AAA", "BBB", "CCC", "DDD")
]
ROWS = [
    {"date": "2000-01-03T00:00:00.000Z", "adjClose": 1.0},
    {"date": "2019-11-20T00:00:00.000Z", "adjClose": 2.0},
]


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


def _fetch(tmp_path, clock, get, **kw):
    log = []
    out = prices.fetch(
        WANTED,
        "secret-key",
        data_dir=tmp_path,
        http_get=get,
        now=clock.now,
        sleep=clock.sleep,
        log=log.append,
        **kw,
    )
    assert "secret-key" not in "\n".join(log)
    return out


def _getter(calls, rows=ROWS):
    def get(url, key):
        calls.append(url.split("/daily/")[1].split("/")[0])
        return rows

    return get


def test_symbol_cap_holds_across_runs_in_a_month(tmp_path):
    clock, calls = Clock(), []
    out = _fetch(tmp_path, clock, _getter(calls), max_symbols=2)
    assert calls == ["AAA", "BBB"] and [t[0] for t in out["left"]] == ["CCC", "DDD"]
    _fetch(tmp_path, clock, _getter(calls), max_symbols=2)
    assert calls == ["AAA", "BBB"]
    clock.t += 40 * 86400
    _fetch(tmp_path, clock, _getter(calls), max_symbols=2)
    assert calls == ["AAA", "BBB", "CCC", "DDD"]


def test_hourly_cap_sleeps(tmp_path):
    clock, calls = Clock(), []
    _fetch(tmp_path, clock, _getter(calls), per_hour=3)
    assert len(calls) == 4
    assert clock.slept == [pytest.approx(3601)]


def test_resume_after_429(tmp_path):
    clock, calls = Clock(), []

    def limited(url, key):
        if "/BBB/" in url:
            raise prices.RateLimited
        return _getter(calls)(url, key)

    out = _fetch(tmp_path, clock, limited)
    assert out["fetched"] == 1 and len(out["left"]) == 3
    _fetch(tmp_path, clock, _getter(calls))
    assert calls == ["AAA", "BBB", "CCC", "DDD"]


def test_404_is_cached_and_server_error_retried(tmp_path):
    def get(url, key):
        if "/AAA/" in url:
            raise prices.HttpFailure(404)
        if "/BBB/" in url:
            raise prices.HttpFailure(500)
        return ROWS

    out = _fetch(tmp_path, Clock(), get)
    assert out["failed"] == ["BBB"] and [t[0] for t in out["left"]] == ["BBB"]


def test_series_from_a_reused_ticker_is_flagged(tmp_path):
    later = [
        {"date": "2021-03-01T00:00:00.000Z", "adjClose": 10.0},
        {"date": "2022-09-30T00:00:00.000Z", "adjClose": 10.1},
    ]
    _fetch(tmp_path, Clock(), _getter([], later), max_symbols=1)
    cached = json.loads(prices.price_path(tmp_path, "AAA", "2000-01-03").read_text())
    assert cached["status"] == "mismatch"


def test_targets_put_delisted_first():
    def entry(ticker, delisted, value):
        return {
            "ticker": ticker,
            "delisted": delisted,
            "floats": {"2015": value},
            "first_price_date": "2000-01-03",
            "last_price_date": "2019-11-20",
            "first_year": 2012,
            "last_year": 2018,
        }

    universe = {
        "entries": [
            entry("BIG", False, 9e11),
            entry("DEAD", True, 6e9),
            entry(None, True, 7e9),
        ]
    }
    assert [t[0] for t in prices.targets(universe)] == ["DEAD", "BIG"]
    assert [t[0] for t in prices.targets(universe, delisted_only=True)] == ["DEAD"]


def test_series_must_cover_the_sec_filing_span():
    rows = [{"date": "2014-01-02T00:00:00.000Z"}, {"date": "2019-11-20T00:00:00.000Z"}]
    listing = ("2014-01-02", "2019-11-20")
    assert prices._status(rows, *listing, 2014, 2019) == "ok"
    assert prices._status(rows, *listing, 2012, 2019) == "mismatch"
    assert prices._status(rows, *listing, 2014, 2021) == "mismatch"


@pytest.mark.parametrize(
    "body", [{"detail": "over your limit"}, "You have run over your limit"]
)
def test_non_list_body_stops_without_burning_the_ledger(tmp_path, body):
    calls = []
    out = _fetch(tmp_path, Clock(), _getter(calls, body))
    assert calls == ["AAA"] and len(out["left"]) == 4
    ledger = json.loads((tmp_path / "tiingo_ledger.json").read_text())
    assert ledger == {"months": {}, "requests": []}


def test_max_symbols_is_clamped_to_the_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(prices.config, "PLAN_SYMBOLS", 1)
    out = _fetch(tmp_path, Clock(), _getter([]), max_symbols=10_000)
    assert out["fetched"] == 1
