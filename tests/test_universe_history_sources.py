"""Alpha Vantage matching, Yahoo cache and the Yahoo/Tiingo cross-check. No network."""

import datetime as dt
import json

import pandas as pd

from universe_history import (
    alphavantage,
    api,
    bridge,
    crosscheck,
    frames,
    prices,
    yahoo,
)

AS_OF = dt.date(2026, 12, 31)
CSV = """symbol,name,exchange,assetType,ipoDate,delistingDate,status
CELG,Celgene Corporation - Common Stock,NASDAQ,Stock,1987-09-01,2019-11-21,Delisted
ACME,Acme Holdings Inc,NYSE,Stock,2000-01-03,2018-03-01,Delisted
ACME,Other Widgets Inc,NYSE,Stock,2019-05-01,2022-01-01,Delisted
FUND,Some Fund,NYSE,ETF,2000-01-01,2018-01-01,Delisted
"""


def _index(tmp_path, body=CSV):
    (tmp_path / "delisted_latest.csv").write_text(body)
    return alphavantage.by_name(alphavantage.load_rows(tmp_path))


def _filer(name, filed="2019-02-26", cik=1):
    f = frames.Filer(cik, name, first_year=2012, last_year=2018)
    f.filed_dates = [filed]
    return f


def _match(filer, index, listings=None, current=None, events=None):
    listings = listings or {"ZZZ": [bridge.Listing("ZZZ", "NYSE", AS_OF, AS_OF)]}
    return bridge.match(
        filer, listings, current or {}, {}, None, {1: events or {}}, AS_OF, index
    )


def test_name_normalization():
    norm = alphavantage.normalize_name
    assert (
        norm("CELGENE CORP /DE/")
        == norm("Celgene Corporation - Common Stock")
        == "CELGENE"
    )


def test_form_25_date_or_filing_date_anchors_the_match(tmp_path):
    index = _index(tmp_path)
    filer = _filer("CELGENE CORP /DE/")
    assert not any(
        m.accepted for m in _match(filer, index)
    )  # filing is 9 months earlier
    found = _match(filer, index, events={"delistings": ["2019-11-20"]})
    assert found[0].accepted and found[0].source == "av_delisted"
    assert (found[0].listing.symbol, str(found[0].listing.end)) == (
        "CELG",
        "2019-11-21",
    )
    assert _match(_filer("CELGENE CORP", filed="2019-10-01"), index)[0].accepted


def test_reused_symbol_never_auto_accepts(tmp_path):
    index = _index(tmp_path)
    found = _match(_filer("ACME CORP"), index, events={"delistings": ["2018-03-02"]})
    assert not found[0].accepted and "reused symbol" in found[0].note


def test_symbol_now_used_by_a_current_company_goes_to_review(tmp_path):
    index = _index(tmp_path)
    found = _match(
        _filer("CELGENE CORP"),
        index,
        current={9: ["CELG"]},
        events={"delistings": ["2019-11-20"]},
    )
    assert not found[0].accepted


def test_tiingo_dates_for_the_symbol_must_fit(tmp_path):
    index = _index(tmp_path)
    late = {"CELG": [bridge.Listing("CELG", "NYSE", dt.date(2021, 1, 4), AS_OF)]}
    found = _match(
        _filer("CELGENE CORP"), index, late, events={"delistings": ["2019-11-20"]}
    )
    assert not found[0].accepted and "do not fit" in found[0].note


def test_av_fetch_caches_caps_and_never_logs_the_key(tmp_path):
    log, calls = [], []

    def get(params):
        calls.append(params.get("date"))
        if params.get("date") == "2015-01-01":
            raise OSError(f"bad url with {params['apikey']}")
        return CSV

    dates = [None, "2015-01-01"] + [f"2016-01-{d:02d}" for d in range(1, 12)]
    assert (
        alphavantage.fetch(dates, "SECRET", tmp_path, http_get=get, log=log.append) == 1
    )
    assert len(calls) == 10 and "SECRET" not in "\n".join(log)
    calls.clear()
    alphavantage.fetch([None], "SECRET", tmp_path, http_get=get, log=log.append)
    assert calls == []


def test_av_limit_message_is_not_cached_or_echoed(tmp_path):
    log = []
    body = '{"Information": "your API key as SECRET has hit the limit"}'
    assert (
        alphavantage.fetch(
            [None], "SECRET", tmp_path, http_get=lambda p: body, log=log.append
        )
        == 1
    )
    assert not list(tmp_path.glob("*.csv")) and "SECRET" not in "".join(log)


def _history(days, factor=1.0, split_at=None, scale=1.0):
    def get(symbol, start):
        index = pd.DatetimeIndex(days)
        splits = [factor if i == split_at else 0.0 for i in range(len(days))]
        close = [50.0 * scale] * len(days)  # split-adjusted, as Yahoo gives it
        return pd.DataFrame(
            {"Close": close, "Adj Close": close, "Stock Splits": splits}, index=index
        )

    return get


DAYS = pd.bdate_range("2016-01-04", periods=300)


def test_yahoo_rows_are_as_traded_and_start_at_the_listing():
    frame = _history(DAYS, factor=2.0, split_at=150)("X", "")
    rows = yahoo.to_rows(frame, DAYS[10].strftime("%Y-%m-%d"))
    assert rows[0]["date"] == DAYS[10].strftime("%Y-%m-%d")
    assert (rows[0]["close"], rows[-1]["close"], rows[140]["splitFactor"]) == (
        100.0,
        50.0,
        2.0,
    )


def _target(symbol="NEW"):
    return (symbol, "2016-01-04", DAYS[-1].strftime("%Y-%m-%d"), 2016, DAYS[-1].year)


def test_living_entry_reads_yahoo_and_dead_entry_tiingo(tmp_path):
    yahoo.fetch(
        [_target()],
        tmp_path,
        history=_history(DAYS),
        sleep=lambda s: None,
        log=lambda m: None,
    )
    entry = api.Entry(
        1, "n", "NEW", "sec_current", 0.9, dt.date(2016, 1, 4), DAYS[-1].date(), False
    )
    assert api.price_source(entry, tmp_path) == "yahoo"
    assert len(api.load_prices(entry, tmp_path)) == 300
    # once delisted, the build prunes the Yahoo cache and only Tiingo is read
    record = {"ticker": "NEW", "first_price_date": "2016-01-04", "delisted": True}
    assert yahoo.prune(tmp_path, [record]) == 1
    assert api.price_source(entry, tmp_path) is None


def test_yahoo_series_starting_too_late_is_not_used(tmp_path):
    yahoo.fetch(
        [_target()],
        tmp_path,
        history=_history(DAYS[100:]),
        sleep=lambda s: None,
        log=lambda m: None,
    )
    assert prices.price_path(tmp_path, "NEW", "2016-01-04").parent.name == "prices"


def _write(path, rows):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"status": "ok", "rows": rows}))


def _rows(**kw):
    return yahoo.to_rows(_history(DAYS, **kw)("X", ""), "2016-01-04")


def test_crosscheck_passes_identical_series_and_fails_a_mismatch(tmp_path):
    _write(
        yahoo.yahoo_path(tmp_path, "NEW", "2016-01-04"), _rows(factor=2.0, split_at=150)
    )
    tiingo = prices.tiingo_path(tmp_path, "NEW", "2016-01-04")
    _write(tiingo, _rows(factor=2.0, split_at=150))
    assert crosscheck.run(tmp_path, [_target()])["passed"]
    _write(tiingo, _rows(factor=2.0, split_at=151))
    report = crosscheck.run(tmp_path, [_target()])
    assert (
        not report["passed"] and len(report["results"]["NEW"]["split_mismatches"]) == 2
    )
    _write(tiingo, _rows(scale=1.02))
    report = crosscheck.run(tmp_path, [_target()])
    assert report["disagree"] == ["NEW"] and "FAILED" in crosscheck.summarize(report)


def test_crosscheck_with_nothing_to_compare_fails(tmp_path):
    assert not crosscheck.run(tmp_path, [_target()])["passed"]


def test_sample_is_stratified_living_only_and_repeatable():
    def entry(n, delisted=False):
        start = f"{1990 + 10 * (n % 3)}-01-02"
        return {
            "ticker": f"T{n}",
            "delisted": delisted,
            "floats": {"2020": 1e9 * n},
            "first_price_date": start,
            "last_price_date": "2026-12-31",
            "first_year": 2012,
            "last_year": 2025,
        }

    universe = {"entries": [entry(n) for n in range(1, 31)] + [entry(99, True)]}
    picked = crosscheck.sample(universe, 9)
    assert len(picked) == 9 == len(set(picked)) and picked == crosscheck.sample(
        universe, 9
    )
    assert {t[1][:3] for t in picked} == {"199", "200", "201"}
    assert "T99" not in {t[0] for t in picked}
    assert len(crosscheck.sample(universe, 100)) == 30


def test_build_uses_alpha_vantage(tmp_path):
    from universe_history import build

    for name in ("frames", "index", "av"):
        (tmp_path / name).mkdir()
    row = {
        "cik": 1,
        "entityName": "CELGENE CORP /DE/",
        "val": 9e10,
        "end": "2019-06-28",
        "accn": "a-1",
    }
    (tmp_path / "frames" / "CY2019Q2I.json").write_text(json.dumps({"data": [row]}))
    (tmp_path / "index" / "2019Q4.idx").write_text(
        "1|CELGENE|10-K|2019-10-01|x/a-1.txt"
    )
    (tmp_path / "company_tickers.json").write_text("{}")
    import zipfile

    with zipfile.ZipFile(tmp_path / "supported_tickers.zip", "w") as z:
        z.writestr(
            "s.csv",
            "ticker,exchange,assetType,priceCurrency,startDate,endDate\n"
            "ZZZ,NYSE,Stock,USD,2000-01-03,2026-12-31\n",
        )
    assert build.build(tmp_path)["entries"][0]["ticker"] is None
    (tmp_path / "av" / "delisted_latest.csv").write_text(CSV)
    got = build.build(tmp_path)["entries"][0]
    assert (got["ticker"], got["ticker_source"], got["price_source"]) == (
        "CELG",
        "av_delisted",
        None,  # nothing fetched yet
    )


def test_former_name_matches_only_within_its_span(tmp_path):
    body = (
        CSV.splitlines()[0]
        + "\nOLDN,Old Name Inc,NYSE,Stock,2000-01-03,2018-03-01,Delisted\n"
    )
    index = _index(tmp_path, body)
    filer = _filer("NEW NAME CORP", filed="2018-02-20")

    def former(start, end, **more):
        events = {
            "former_names": [{"name": "OLD NAME INC", "from": start, "to": end}],
            **more,
        }
        return _match(filer, index, events=events)

    # delisted under its old name: inside the span and matching its final Form 25
    found = former("2001-05-01", "2018-03-15", delistings=["2018-03-02"])
    assert found[0].accepted and found[0].listing.symbol == "OLDN"
    # renamed in January 2018, delisted six weeks later: review, not accepted
    late = former("2001-05-01", "2018-01-15", delistings=["2018-03-02"])
    assert late[0].listing.symbol == "OLDN" and not late[0].accepted
    assert "not held" in late[0].note
    assert not any(
        m.accepted for m in former("2001-05-01", "2017-06-30")
    )  # 244 days before
    assert not any(
        m.accepted for m in former("2018-04-01", "2019-01-01")
    )  # name came later
