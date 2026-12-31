"""Universe build: pre-filter, CIK -> ticker bridge, ticker reuse, public API."""

import csv
import json
import zipfile

import pytest

from universe_history import large_universe, load_prices
from universe_history import bridge, build, frames, prices, sources

FB, META, MON, CELG, SIVB, SMALL, CTL = 1, 2, 3, 4, 5, 6, 7

TICKERS_CSV = """ticker,exchange,assetType,priceCurrency,startDate,endDate
FB,NYSE ARCA,ETF,USD,2025-06-26,2026-12-29
FB,NASDAQ,Stock,USD,2025-07-01,2026-12-29
META,NASDAQ,Stock,USD,2012-05-18,2026-12-29
MON,NYSE,Stock,USD,2000-10-18,2018-06-07
MON,NYSE,Stock,USD,2021-03-01,2022-09-30
CELG,NASDAQ,Stock,USD,1987-09-01,2019-11-20
SIVBQ,PINK,Stock,USD,1987-10-23,2024-11-06
LUMN,NYSE,Stock,USD,1984-07-19,2026-12-29
MNST,SHE,Stock,CNY,2000-01-01,2026-12-29
"""


def _row(cik, name, val, year):
    return {"cik": cik, "entityName": name, "val": val, "end": f"{year}-06-30",
            "accn": f"000-{year}-{cik}"}


@pytest.fixture
def data_dir(tmp_path):
    by_year = {
        2012: [_row(META, "Meta Platforms, Inc.", 40e9, 2012),
               _row(MON, "MONSANTO CO /NEW/", 45e9, 2012), _row(CELG, "CELGENE CORP /DE/", 27e9, 2012),
               _row(SIVB, "SVB FINANCIAL GROUP", 2.6e9, 2012), _row(SMALL, "TINY CO", 1e8, 2012),
               _row(CTL, "CENTURYLINK, INC", 24e9, 2012)],
        2017: [_row(MON, "MONSANTO CO /NEW/", 52e9, 2017), _row(CELG, "CELGENE CORP /DE/", 98e9, 2017),
               _row(CTL, "LUMEN TECHNOLOGIES, INC.", 13e9, 2017),
               _row(SMALL, "TINY CO", 9e15, 2017)],  # unit error
        2021: [_row(SIVB, "SVB FINANCIAL GROUP", 30e9, 2021),
               _row(META, "Meta Platforms, Inc.", 800e9, 2021)],
    }
    (tmp_path / "frames").mkdir()
    for year, rows in by_year.items():
        (tmp_path / "frames" / f"CY{year}Q2I.json").write_text(json.dumps({"data": rows}))
    with zipfile.ZipFile(tmp_path / "supported_tickers.zip", "w") as z:
        z.writestr("supported_tickers.csv", TICKERS_CSV)
    current = {"0": {"cik_str": META, "ticker": "META"}, "1": {"cik_str": CTL, "ticker": "LUMN"}}
    (tmp_path / "company_tickers.json").write_text(json.dumps(current))
    hints = {MON: {"cover_symbols": [], "filing_symbols": ["MON"]},
             CELG: {"cover_symbols": ["CELG"], "filing_symbols": []},
             SIVB: {"cover_symbols": [], "filing_symbols": ["SIVB"]}}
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


def test_matches_by_source(data_dir):
    got = _by_cik(data_dir)
    assert (got[META]["ticker"], got[META]["ticker_source"]) == ("META", "sec_current")
    assert got[CTL]["ticker"] == "LUMN" and not got[CTL]["delisted"]
    assert (got[CELG]["ticker"], got[CELG]["ticker_source"]) == ("CELG", "cover_symbol")
    assert got[CELG]["delisted"] and got[CELG]["last_price_date"] == "2019-11-20"
    assert (got[SIVB]["ticker"], got[SIVB]["ticker_source"]) == ("SIVBQ", "filing_name")


def test_duplicate_ticker_picks_listing_that_fits(data_dir):
    got = _by_cik(data_dir)
    assert got[MON]["ticker"] == "MON"
    assert got[MON]["first_price_date"] == "2000-10-18"


def test_reused_ticker_is_never_accepted(data_dir):
    filers, _ = frames.load_filers(data_dir / "frames")
    listings = bridge.load_listings(data_dir / "supported_tickers.zip")
    old_meta = filers[META]  # as if only the old symbol were known
    found = bridge.match(old_meta, listings, {}, {META: {"filing_symbols": ["FB"]}})
    assert all(m.listing.symbol != "FB" for m in found)
    assert not any(m.accepted for m in found)
    assert bridge.rejected_symbols(old_meta, listings, {}, {META: {"filing_symbols": ["FB"]}}) == ["FB"]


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
    assert got[CELG]["ticker_source"] == "override" and got[CELG]["match_confidence"] == 1.0
    assert got[META]["ticker"] is None


def test_large_universe_is_point_in_time(data_dir):
    result = build.build(data_dir)
    assert {e.cik for e in large_universe(2012, data_dir)} == {META, MON, CELG, CTL}
    assert {e.cik for e in large_universe(2021, data_dir)} == {META, SIVB}
    assert "Symbols that will use Tiingo quota: 5" in build.summarize(result)
    with pytest.raises(ValueError):
        large_universe(2005, data_dir)


def test_load_prices_hides_failed_validation(data_dir):
    build.build(data_dir)
    celg = next(e for e in large_universe(2017, data_dir) if e.cik == CELG)
    assert load_prices(celg, data_dir) == []
    path = prices.price_path(data_dir, "CELG", "1987-09-01")
    path.parent.mkdir()
    rows = [{"date": "2019-11-20T00:00:00.000Z", "adjClose": 108.24}]
    path.write_text(json.dumps({"status": "mismatch", "rows": rows}))
    assert load_prices(celg, data_dir) == []
    path.write_text(json.dumps({"status": "ok", "rows": rows}))
    assert load_prices(celg, data_dir)[0][1] == 108.24


def test_filing_page_parsers():
    index = {"directory": {"item": [{"name": "celg-20181231.xsd"}, {"name": "celg-20181231_cal.xml"},
                                    {"name": "R1.htm"}]}}
    assert sources.filing_symbols(index) == ["CELG"]
    page = ("<a onclick=\"Show.showAR( this, 'defref_dei_TradingSymbol', window );\">Trading Symbol</a>"
            "</td>\n<td class=\"text\">BRK.B<span></span></td>")
    assert sources.cover_symbols(page) == ["BRK-B"]
