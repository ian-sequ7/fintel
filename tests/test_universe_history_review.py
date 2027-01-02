"""Cross-check coverage and return basis, Alpha Vantage guards, history_start."""

import datetime as dt
import json

import pandas as pd
import pytest

from universe_history import (
    alphavantage,
    api,
    bridge,
    config,
    crosscheck,
    frames,
    prices,
    yahoo,
)

AS_OF = dt.date(2026, 12, 31)
DAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2016-01-04", periods=900)]
HEADER = "symbol,name,exchange,assetType,ipoDate,delistingDate,status\n"


def _rows(days=DAYS, adj=lambda i: 50.0):
    return [
        {"date": d, "close": 50.0, "adjClose": adj(i), "splitFactor": 1.0}
        for i, d in enumerate(days)
    ]


def test_identical_series_agree():
    result = crosscheck.compare(_rows(), _rows())
    assert result["ok"] and result["return_shares"] == {"252": 1.0, "756": 1.0}


def test_adj_close_off_by_two_fails():
    result = crosscheck.compare(_rows(adj=lambda i: 100.0), _rows())
    assert (
        not result["ok"] and result["adj_share"] == 0.0 and result["raw_share"] == 1.0
    )


def test_split_only_adjustment_fails_the_return_check():
    # the other source reinvests a 2% yearly dividend; this one does not
    total_return = _rows(adj=lambda i: 50.0 * 1.02 ** (i / 252))
    result = crosscheck.compare(_rows(), total_return)
    assert result["return_shares"] == {"252": 0.0, "756": 0.0} and not result["ok"]


@pytest.mark.parametrize("side", [0, 1])
def test_either_source_missing_over_two_percent_of_days_fails(side):
    series = [_rows(), _rows()]
    series[side] = [r for i, r in enumerate(series[side]) if i % 30 != 5]  # about 3.3%
    assert not crosscheck.compare(*series)["ok"]
    series[side] = [r for i, r in enumerate(_rows()) if i % 100 != 5]  # 1%
    assert crosscheck.compare(*series)["ok"]


def test_ninety_percent_of_the_sample_must_be_comparable(tmp_path):
    targets = [(f"S{n}", DAYS[0], DAYS[-1], 2016, 2019) for n in range(10)]
    for n, (symbol, start, *_) in enumerate(targets):
        if n < 8:
            for path in (
                yahoo.yahoo_path(tmp_path, symbol, start),
                prices.tiingo_path(tmp_path, symbol, start),
            ):
                path.parent.mkdir(exist_ok=True)
                path.write_text(json.dumps({"status": "ok", "rows": _rows()}))
    assert not crosscheck.run(tmp_path, targets)["passed"]
    assert crosscheck.run(tmp_path, targets[:8])["passed"]


def test_yahoo_adj_close_is_the_dividend_adjusted_column():
    frame = pd.DataFrame(
        {"Close": [50.0], "Adj Close": [47.5], "Stock Splits": [0.0]},
        index=pd.DatetimeIndex(["2016-01-04"]),
    )
    assert yahoo.to_rows(frame, "2016-01-01")[0]["adjClose"] == 47.5


def _match(body, tmp_path, name="ACME CORP", hints=None, former=None, last_year=2017):
    (tmp_path / "delisted_latest.csv").write_text(HEADER + body)
    index = alphavantage.by_name(alphavantage.load_rows(tmp_path))
    filer = frames.Filer(1, name, first_year=2012, last_year=last_year)
    filer.filed_dates = ["2018-02-20"]
    listings = {"ZZZ": [bridge.Listing("ZZZ", "NYSE", AS_OF, AS_OF)]}
    events = {1: {"former_names": former or []}}
    return bridge.match(filer, listings, {}, hints or {}, None, events, AS_OF, index)


def _accepted(found):
    return [m.listing.symbol for m in found if m.accepted]


ACME = "ACME,Acme Inc,NYSE,Stock,2000-01-03,2018-03-01,Delisted\n"


def test_exact_name_is_accepted(tmp_path):
    assert _accepted(_match(ACME, tmp_path)) == ["ACME"]


def test_similar_name_goes_to_review(tmp_path):
    found = _match(ACME.replace("Acme Inc", "Acme Holdings Inc"), tmp_path)
    assert not _accepted(found) and "only similar" in found[0].note


@pytest.mark.parametrize(
    "asset,dates", [("ETF", "2019-01-02,2021-01-04"), ("ETF", "null,null")]
)
def test_any_other_asset_on_the_symbol_counts_as_reuse(tmp_path, asset, dates):
    found = _match(ACME + f"ACME,Some Fund,NYSE,{asset},{dates},Delisted\n", tmp_path)
    assert not _accepted(found) and "reused symbol" in found[0].note


def test_conflict_with_the_cover_symbol_goes_to_review(tmp_path):
    found = _match(ACME, tmp_path, hints={1: {"cover_symbols": ["ACMX"]}})
    assert not _accepted(found)


def _former(name, start, end):
    return {"name": name, "from": start, "to": end}


def test_former_name_reused_by_an_unrelated_company(tmp_path):
    old = [_former("ACME INC", "2001-01-01", "2013-06-30")]
    # a newcomer took the name after the rename and delisted near our last filing
    later = ACME.replace("2000-01-03", "2014-05-01")
    assert not _accepted(_match(later, tmp_path, name="NEWCO", former=old))
    # an older unrelated holder of the name: outside the span it does not count
    assert not _accepted(_match(ACME, tmp_path, name="NEWCO", former=old))
    # inside the span, but delisted before our company's last float
    long_span = [_former("ACME INC", "2001-01-01", "2019-06-30")]
    found = _match(ACME, tmp_path, name="NEWCO", former=long_span, last_year=2019)
    assert not _accepted(found) and "before the last float" in found[0].note


def test_overlapping_former_name_spans(tmp_path):
    spans = [
        _former("ACME INC", "2001-01-01", "2018-01-31"),
        _former("ACME CORP", "2010-01-01", "2018-02-28"),
    ]
    # delisted a month after both spans closed: the filer had its new name by then
    assert not _accepted(_match(ACME, tmp_path, name="NEWCO", former=spans))
    spans.append(_former("ACME INC", "2001-01-01", "2018-06-30"))
    assert _accepted(_match(ACME, tmp_path, name="NEWCO", former=spans)) == ["ACME"]
    two = ACME + "ACMB,Bravo Inc,NYSE,Stock,2000-01-03,2018-03-01,Delisted\n"
    spans.append(_former("BRAVO INC", "2001-01-01", "2018-06-30"))  # both held
    assert not _accepted(_match(two, tmp_path, name="NEWCO", former=spans))


def _entry(ticker, end):
    return api.Entry(
        1, "n", ticker, "sec_current", 0.9, dt.date(2013, 1, 2), end, False
    )


def test_history_start_applies_to_load_prices_and_yahoo_fetch(tmp_path, monkeypatch):
    assert config.history_start("DELL", "2026-12-31") == "2018-12-28"
    assert config.history_start("DELL", "2013-10-29") is None  # the older Dell Inc
    path = prices.tiingo_path(tmp_path, "DELL", "2013-01-02")
    path.parent.mkdir()
    rows = [
        {"date": d, "close": 1.0, "adjClose": 1.0} for d in ("2018-12-27", "2018-12-28")
    ]
    path.write_text(json.dumps({"status": "ok", "rows": rows}))
    assert [str(d) for d, _ in api.load_prices(_entry("DELL", AS_OF), tmp_path)] == [
        "2018-12-28"
    ]
    asked = []

    def history(symbol, since):
        asked.append(since)
        raise OSError

    yahoo.fetch(
        [("DELL", "2013-01-02", "2026-12-31", 2012, 2025)],
        tmp_path,
        history=history,
        sleep=lambda s: None,
        log=lambda m: None,
    )
    assert asked == ["2018-12-28"]


def _row(symbol, name, delisted):
    return f"{symbol},{name},NYSE,Stock,2000-01-03,{delisted},Delisted\n"


OLD = [_former("ACME INC", "2001-01-01", "2017-12-01")]


def test_newcomer_reusing_the_old_name_inside_the_grace(tmp_path):
    found = _match(
        _row("ACME", "Acme Inc", "2018-02-19"), tmp_path, name="NEWCO", former=OLD
    )
    assert found and not _accepted(found) and "not held" in found[0].note


def test_namesake_delisted_within_the_old_name_span(tmp_path):
    found = _match(
        _row("ACME", "Acme Inc", "2017-11-30"), tmp_path, name="NEWCO", former=OLD
    )
    assert found and not _accepted(found)


def test_old_name_delisting_years_before_the_last_float(tmp_path):
    old = [_former("ACME INC", "2001-01-01", "2015-01-01")]
    body = _row("ACME", "Acme Inc", "2014-06-01")
    found = _match(body, tmp_path, name="NEWCO", former=old, last_year=2018)
    assert not _accepted(found)


def test_only_the_final_form_25_anchors_a_match(tmp_path):
    (tmp_path / "delisted_latest.csv").write_text(
        HEADER + _row("ACME", "Acme Inc", "2018-03-01")
    )
    index = alphavantage.by_name(alphavantage.load_rows(tmp_path))
    filer = frames.Filer(1, "ACME INC", first_year=2012, last_year=2017)
    filer.filed_dates = ["2020-06-01"]
    listings = {"ZZZ": [bridge.Listing("ZZZ", "NYSE", AS_OF, AS_OF)]}

    def run(delistings):
        events = {1: {"delistings": delistings}}
        return _accepted(
            bridge.match(filer, listings, {}, {}, None, events, AS_OF, index)
        )

    assert run(["2018-03-01"]) == ["ACME"]
    assert (
        run(["2018-03-01", "2020-05-01"]) == []
    )  # an earlier Form 25 was for something else
