"""universe.json follows what was fetched; build warns about stale submissions. No network."""

import datetime as dt
import json
import zipfile

from universe_history import api, build, prices, reconcile, yahoo


def _entry(delisted):
    return {
        "ticker": "ABC",
        "ticker_source": "sec_current",
        "delisted": delisted,
        "first_price_date": "2000-01-03",
        "last_price_date": "2019-01-02",
        "price_source": "tiingo" if delisted else "yahoo",
        "partial_coverage": False,
    }


def _cache(path, status):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"status": status, "rows": []}))


def test_rejected_series_unmatches_the_entry(tmp_path):
    _cache(prices.tiingo_path(tmp_path, "ABC", "2000-01-03"), "mismatch")
    (tmp_path / "universe.json").write_text(json.dumps({"entries": [_entry(True)]}))
    assert reconcile.reconcile(tmp_path) == 1
    got = json.loads((tmp_path / "universe.json").read_text())["entries"][0]
    assert got["ticker"] is None and got["rejected_ticker"] == "ABC"
    assert got["rejected_because"] == "tiingo: mismatch"


def test_living_entry_keeps_a_usable_fallback_and_records_it(tmp_path):
    _cache(yahoo.yahoo_path(tmp_path, "ABC", "2000-01-03"), "mismatch")
    _cache(prices.tiingo_path(tmp_path, "ABC", "2000-01-03"), "ok")
    entries = [_entry(False)]
    assert reconcile.apply(entries, tmp_path) == 0
    assert (entries[0]["ticker"], entries[0]["price_source"]) == ("ABC", "tiingo")


def test_unfetched_entry_is_untouched(tmp_path):
    entries = [_entry(True)]
    assert reconcile.apply(entries, tmp_path) == 0 and entries[0]["ticker"] == "ABC"


def test_build_warns_when_no_submission_has_former_names(tmp_path):
    for name in ("frames", "index", "submissions"):
        (tmp_path / name).mkdir()
    row = {"cik": 1, "entityName": "X", "val": 9e10, "end": "2019-06-28", "accn": "a-1"}
    (tmp_path / "frames" / "CY2019Q2I.json").write_text(json.dumps({"data": [row]}))
    (tmp_path / "index" / "2019Q3.idx").write_text("1|X|10-K|2019-08-01|x/a-1.txt")
    (tmp_path / "company_tickers.json").write_text("{}")
    with zipfile.ZipFile(tmp_path / "supported_tickers.zip", "w") as z:
        z.writestr(
            "s.csv",
            "ticker,exchange,assetType,priceCurrency,startDate,endDate\n"
            "ZZZ,NYSE,Stock,USD,2000-01-03,2026-12-31\n",
        )
    path = tmp_path / "submissions" / "1.json"
    path.write_text(json.dumps({"sic": "1"}))
    assert "former_names" in build.summarize(build.build(tmp_path))
    path.write_text(json.dumps({"sic": "1", "former_names": []}))
    assert build.build(tmp_path)["warnings"] == []


def test_recorded_source_is_the_one_load_prices_reads(tmp_path):
    rows = [{"date": "2019-01-02", "adjClose": 1.0}]
    for delisted, path_of, source in (
        (False, yahoo.yahoo_path, "yahoo"),
        (False, prices.tiingo_path, "tiingo"),
        (True, prices.tiingo_path, "tiingo"),
    ):
        data = tmp_path / f"{source}{delisted}"
        data.mkdir()
        path = path_of(data, "ABC", "2000-01-03")
        path.parent.mkdir()
        path.write_text(json.dumps({"status": "ok", "rows": rows}))
        entries = [dict(_entry(delisted), price_source=None)]
        reconcile.apply(entries, data)
        entry = api.Entry(
            1,
            "n",
            "ABC",
            "sec_current",
            0.9,
            dt.date(2000, 1, 3),
            dt.date(2019, 1, 2),
            delisted,
        )
        assert entries[0]["price_source"] == source == api.price_source(entry, data)
        assert len(api.load_prices(entry, data)) == 1
