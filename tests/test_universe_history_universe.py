"""Universe build: pre-filter, CIK -> ticker bridge, ticker reuse, public API."""

import csv
import datetime as dt
import json
import zipfile

import pytest

from universe_history import large_universe, load_prices
from universe_history import bridge, build, frames, prices, sources

FB, META, MON, CELG, SIVB, SMALL, CTL, MAY, NDA = 1, 2, 3, 4, 5, 6, 7, 8, 9

TICKERS_CSV = """ticker,exchange,assetType,priceCurrency,startDate,endDate
FB,NYSE ARCA,ETF,USD,2025-06-26,2026-12-29
FB,NASDAQ,Stock,USD,2025-07-01,2026-12-29
META,NASDAQ,Stock,USD,2012-05-18,2026-12-29
MON,NYSE,Stock,USD,2000-10-18,2018-06-07
MON,NYSE,Stock,USD,2021-03-01,2022-09-30
CELG,NASDAQ,Stock,USD,1987-09-01,2019-11-20
SIVBQ,PINK,Stock,USD,1987-10-23,2023-11-06
LUMN,NYSE,Stock,USD,1984-07-19,2026-12-29
NDAQ,NASDAQ,Stock,USD,2002-07-01,2026-12-29
MNST,SHE,Stock,CNY,2000-01-01,2026-12-29
"""


def _row(cik, name, val, year):
    return {
        "cik": cik,
        "entityName": name,
        "val": val,
        "end": f"{year}-06-30",
        "accn": f"000-{year}-{cik}",
    }


@pytest.fixture
def data_dir(tmp_path):
    by_year = {
        2012: [
            _row(META, "Meta Platforms, Inc.", 40e9, 2012),
            _row(MON, "MONSANTO CO /NEW/", 45e9, 2012),
            _row(CELG, "CELGENE CORP /DE/", 27e9, 2012),
            _row(SIVB, "SVB FINANCIAL GROUP", 2.6e9, 2012),
            _row(SMALL, "TINY CO", 1e8, 2012),
            _row(CTL, "CENTURYLINK, INC", 24e9, 2012),
        ],
        2017: [
            _row(MON, "MONSANTO CO /NEW/", 52e9, 2017),
            _row(CELG, "CELGENE CORP /DE/", 98e9, 2017),
            _row(CTL, "LUMEN TECHNOLOGIES, INC.", 13e9, 2017),
            _row(SMALL, "TINY CO", 9e15, 2017),
        ],  # unit error
        2021: [
            _row(SIVB, "SVB FINANCIAL GROUP", 30e9, 2021),
            _row(META, "Meta Platforms, Inc.", 800e9, 2021),
        ],
    }
    (tmp_path / "frames").mkdir()
    for year, rows in by_year.items():
        (tmp_path / "frames" / f"CY{year}Q2I.json").write_text(
            json.dumps({"data": rows})
        )
    with zipfile.ZipFile(tmp_path / "supported_tickers.zip", "w") as z:
        z.writestr("supported_tickers.csv", TICKERS_CSV)
    current = {
        "0": {"cik_str": META, "ticker": "META"},
        "1": {"cik_str": CTL, "ticker": "LUMN"},
    }
    (tmp_path / "index").mkdir()
    lines = ["CIK|Company Name|Form Type|Date Filed|Filename", "-" * 40]
    for year, rows in by_year.items():
        # calendar fiscal year: the 10-K for a June float arrives the next February
        lines += [
            f"{r['cik']}|X|10-K|{year + 1}-02-20|edgar/data/{r['cik']}/{r['accn']}.txt"
            for r in rows
        ]
    (tmp_path / "index" / "2013Q1.idx").write_text("\n".join(lines))
    (tmp_path / "company_tickers.json").write_text(json.dumps(current))
    hints = {
        MON: {"cover_symbols": [], "filing_symbols": ["MON"]},
        CELG: {"cover_symbols": ["CELG"], "filing_symbols": []},
        SIVB: {"cover_symbols": [], "filing_symbols": ["SIVB"]},
    }
    (tmp_path / "cover_hints.json").write_text(json.dumps(hints))
    return tmp_path


def _by_cik(data_dir):
    return {e["cik"]: e for e in build.build(data_dir)["entries"]}


def test_periods_cover_all_quarters():
    assert frames.periods(range(2015, 2016)) == [f"CY2015Q{q}I" for q in (1, 2, 3, 4)]


def test_prefilter_threshold_and_unit_errors(data_dir):
    filers, dropped = frames.load_filers(data_dir / "frames")
    assert dropped == 1
    assert {f.cik for f in frames.prefilter(filers)} == {META, MON, CELG, SIVB, CTL}
    assert {f.cik for f in frames.prefilter(filers, 50e9)} == {META, MON, CELG}
    assert (filers[SIVB].first_year, filers[SIVB].last_year) == (2012, 2021)


def _listings(data_dir):
    return bridge.load_listings(data_dir / "supported_tickers.zip")


def _filer(cik, first=2012, last=2018, name="X"):
    return frames.Filer(cik, name, first_year=first, last_year=last)


def test_q_fallback_never_maps_to_an_exchange_listing(data_dir):
    hints = {NDA: {"cover_symbols": ["NDA"]}}
    found = bridge.match(_filer(NDA), _listings(data_dir), {}, hints)
    assert [m.listing.symbol for m in found] == ["NDAQ"] and not found[0].accepted


def test_filename_prefix_and_long_running_listing_need_review(data_dir):
    listings = _listings(data_dir)
    by_name = bridge.match(
        _filer(MON, 2012, 2017), listings, {}, {MON: {"filing_symbols": ["MON"]}}
    )
    assert by_name[0].listing.symbol == "MON" and not by_name[0].accepted
    hints = {CTL: {"cover_symbols": ["LUMN"]}}
    gone = bridge.match(_filer(CTL, 2012, 2017), listings, {}, hints)
    assert not gone[0].accepted and "well past" in gone[0].note
    assert bridge.match(_filer(CTL, 2012, 2017), listings, {CTL: ["LUMN"]}, {})[
        0
    ].accepted


def test_preferred_and_warrant_symbols_are_never_accepted(data_dir):
    listings = _listings(data_dir)
    for symbol in ("BAC-PK", "BAC-P-K", "XYZ-WS", "ABCDW"):
        assert not bridge.is_common(symbol)
    assert all(bridge.is_common(s) for s in ("BRK-B", "GOOGL", "SIVBQ", "SNOW"))
    listings["CELG-PA"] = listings["CELG"]
    found = bridge.match(
        _filer(CELG), listings, {}, {CELG: {"cover_symbols": ["CELG-PA", "CELG"]}}
    )
    assert found[0].listing.symbol == "CELG"


def test_two_claims_on_one_listing_both_go_to_review(data_dir):
    current = {
        "0": {"cik_str": META, "ticker": "META"},
        "1": {"cik_str": CTL, "ticker": "META"},
    }
    (data_dir / "company_tickers.json").write_text(json.dumps(current))
    (data_dir / "frames" / "CY2012Q3I.json").write_text(
        json.dumps({"data": [_row(CTL, "OTHER", 24e9, 2012)]})
    )
    listings = data_dir / "supported_tickers.zip"
    with zipfile.ZipFile(listings, "w") as z:
        z.writestr("s.csv", TICKERS_CSV.replace("2012-05-18", "2011-05-18"))
    got = _by_cik(data_dir)
    assert got[META]["ticker"] is None and got[CTL]["ticker"] is None


def test_mistyped_override_fails(data_dir):
    for body in (f"{CELG},CELGG", "999,CELG"):
        (data_dir / "overrides.csv").write_text(f"cik,ticker\n{body}\n")
        with pytest.raises(ValueError, match="overrides.csv"):
            build.build(data_dir)


def test_matches_by_source(data_dir):
    got = _by_cik(data_dir)
    assert (got[META]["ticker"], got[META]["ticker_source"]) == ("META", "sec_current")
    assert got[CTL]["ticker"] == "LUMN" and not got[CTL]["delisted"]
    assert (got[CELG]["ticker"], got[CELG]["ticker_source"]) == ("CELG", "cover_symbol")
    assert got[CELG]["delisted"] and got[CELG]["last_price_date"] == "2019-11-20"
    assert got[SIVB]["ticker"] is None and got[SIVB]["match_confidence"] == 0.5
    (data_dir / "cover_hints.json").write_text(
        json.dumps({SIVB: {"cover_symbols": ["SIVB"]}})
    )
    assert _by_cik(data_dir)[SIVB]["ticker"] == "SIVBQ"


def test_duplicate_ticker_picks_listing_that_fits(data_dir):
    got = _by_cik(data_dir)
    assert got[MON]["ticker"] is None
    (data_dir / "cover_hints.json").write_text(
        json.dumps({MON: {"cover_symbols": ["MON"]}})
    )
    got = _by_cik(data_dir)
    assert (got[MON]["ticker"], got[MON]["first_price_date"]) == ("MON", "2000-10-18")


def test_reused_ticker_is_never_accepted(data_dir):
    filers, _ = frames.load_filers(data_dir / "frames")
    listings = bridge.load_listings(data_dir / "supported_tickers.zip")
    old_meta = filers[META]  # as if only the old symbol were known
    found = bridge.match(old_meta, listings, {}, {META: {"filing_symbols": ["FB"]}})
    assert all(m.listing.symbol != "FB" for m in found)
    assert not any(m.accepted for m in found)
    assert bridge.rejected_symbols(
        old_meta, listings, {}, {META: {"filing_symbols": ["FB"]}}
    ) == ["FB"]


def test_name_guess_goes_to_review_not_accepted(data_dir):
    (data_dir / "cover_hints.json").write_text("{}")
    got = _by_cik(data_dir)
    assert got[CELG]["ticker"] is None and got[CELG]["delisted"]
    assert 0 < got[CELG]["match_confidence"] <= 0.5
    with (data_dir / "review.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if int(r["cik"]) == CELG]
    assert rows[0]["suggested_ticker"] == "CELG" and rows[0]["source"] == "name_guess"


def test_override_accepts_and_rejects(data_dir):
    (data_dir / "overrides.csv").write_text(f"cik,ticker\n{CELG},CELG\n{META},\n")
    got = _by_cik(data_dir)
    assert (
        got[CELG]["ticker_source"] == "override"
        and got[CELG]["match_confidence"] == 1.0
    )
    assert got[META]["ticker"] is None


def _large(year, data_dir, **kw):
    return {e.cik for e in large_universe(year, data_dir=data_dir, **kw)}


def test_large_universe_is_point_in_time(data_dir):
    result = build.build(data_dir)
    assert (
        _large(2013, data_dir) == set()
    )  # June 2012 floats are filed in February 2013
    assert _large(2014, data_dir) == {META, MON, CELG, CTL}
    assert _large(2014, data_dir, cutoff=dt.date(2013, 2, 19)) == set()
    assert _large(2023, data_dir) == {META, SIVB}
    assert "Symbols that will use Tiingo quota: 3" in build.summarize(result)
    with pytest.raises(ValueError):
        large_universe(2005, data_dir=data_dir)


def test_may_fiscal_year_filer_waits_for_its_filing(data_dir):
    # FY ends May 2016: the float is dated November 2015 and filed in July 2016.
    row = {
        "cik": MAY,
        "entityName": "MAY CO",
        "val": 20e9,
        "end": "2015-11-30",
        "accn": "may-1",
    }
    (data_dir / "frames" / "CY2015Q4I.json").write_text(json.dumps({"data": [row]}))
    (data_dir / "index" / "2016Q3.idx").write_text(
        f"{MAY}|MAY CO|10-K|2016-07-20|a/may-1.txt"
    )
    build.build(data_dir)
    assert MAY not in _large(2016, data_dir)
    assert MAY not in _large(2016, data_dir, cutoff=dt.date(2016, 7, 19))
    assert MAY in _large(2016, data_dir, cutoff=dt.date(2016, 7, 20))
    assert MAY in _large(2017, data_dir)


def test_load_prices_hides_failed_validation(data_dir):
    build.build(data_dir)
    celg = next(e for e in large_universe(2019, data_dir=data_dir) if e.cik == CELG)
    assert load_prices(celg, data_dir) == []
    path = prices.price_path(data_dir, "CELG", "1987-09-01")
    path.parent.mkdir()
    rows = [{"date": "2019-11-20T00:00:00.000Z", "adjClose": 108.24}]
    path.write_text(json.dumps({"status": "mismatch", "rows": rows}))
    assert load_prices(celg, data_dir) == []
    path.write_text(json.dumps({"status": "ok", "rows": rows}))
    assert load_prices(celg, data_dir)[0][1] == 108.24


def test_filing_page_parsers():
    index = {
        "directory": {
            "item": [
                {"name": "celg-20181231.xsd"},
                {"name": "celg-20181231_cal.xml"},
                {"name": "R1.htm"},
            ]
        }
    }
    assert sources.filing_symbols(index) == ["CELG"]
    page = (
        "<tr><td><a onclick=\"Show.showAR( this, 'defref_dei_TradingSymbol', window );\">Trading Symbol</a>"
        '</td>\n<td class="text">BRK.B<span></span></td>'
    )
    assert sources.cover_symbols(page) == ["BRK-B"]


def test_empty_symbol_cell_yields_nothing():
    page = (
        "<tr><td><a onclick=\"Show.showAR( this, 'defref_dei_TradingSymbol', window );\">Trading"
        ' Symbol</a></td>\n<td class="text">&#160;<span></span></td></tr>\n'
        '<tr><td>Security Exchange Name</td>\n<td class="text">NYSE<span></span></td></tr>'
    )
    assert sources.cover_symbols(page) == []


def test_commodity_funds_are_not_companies(data_dir):
    (data_dir / "submissions").mkdir()
    (data_dir / "submissions" / f"{CELG}.json").write_text(json.dumps({"sic": "6221"}))
    assert CELG not in _by_cik(data_dir)
