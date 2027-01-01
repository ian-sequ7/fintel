"""Dated evidence (Form 25, renames), scale errors and commodity funds. No network."""

import datetime as dt
import json

from universe_history import bridge, frames, prices, sources
from universe_history.build import _demote_shared_prefix

AS_OF = dt.date(2026, 12, 31)


def _listing(symbol, start, end, exchange="NYSE"):
    return bridge.Listing(
        symbol, exchange, dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    )


def _listings(*rows):
    out = {}
    for row in rows:
        out.setdefault(row.symbol, []).append(row)
    return out


def _filer(name, first, last, cik=1):
    return frames.Filer(cik, name, first_year=first, last_year=last)


def _match(filer, listings, current=None, hint=None, events=None):
    return bridge.match(
        filer, listings, current or {}, {1: hint or {}}, None, {1: events or {}}, AS_OF
    )


def test_form_25_date_confirms_a_filename_prefix():
    listings = _listings(_listing("COL", "2001-06-15", "2018-11-26"))
    filer, hint = (
        _filer("ROCKWELL COLLINS INC", 2012, 2018),
        {"filing_symbols": ["COL"]},
    )
    assert not _match(filer, listings, hint=hint)[0].accepted
    far = _match(filer, listings, hint=hint, events={"delistings": ["2017-01-03"]})
    assert not far[0].accepted
    found = _match(filer, listings, hint=hint, events={"delistings": ["2018-11-27"]})
    assert found[0].accepted and found[0].source == "filing_name"


def test_form_25_date_confirms_a_name_only_when_it_abbreviates():
    end = {"delistings": ["2016-09-26"]}
    initials = _listings(_listing("TFCF", "2004-01-02", "2016-09-26"))
    fox = _filer("TWENTY-FIRST CENTURY FOX, INC.", 2012, 2016)
    assert _match(fox, initials, events=end)[0].source == "name_delisting"
    # STR is a subsequence of STARWOOD and delisted the same week, but is another company
    other = _listings(_listing("STR", "2004-01-02", "2016-09-26"))
    found = _match(_filer("STARWOOD HOTEL & RESORTS", 2012, 2016), other, events=end)
    assert found and not found[0].accepted


def test_documented_rename_gives_partial_coverage():
    listings = _listings(_listing("NOVT", "2016-01-04", "2026-12-31", "NASDAQ"))
    filer, current = _filer("NOVANTA INC.", 2012, 2025), {1: ["NOVT"]}
    assert not _match(filer, listings, current)
    found = _match(filer, listings, current, events={"renames": ["2016-05-06"]})
    assert found[0].accepted and found[0].partial
    assert not _match(filer, listings, current, events={"renames": ["2019-05-06"]})
    assert not _match(
        filer, listings, events={"renames": ["2016-05-06"]}
    )  # not SEC's ticker


def test_partial_coverage_series_is_checked_from_the_listing_start():
    entry = {
        "ticker": "NOVT",
        "first_price_date": "2016-01-04",
        "last_price_date": "2026-12-31",
        "first_year": 2012,
        "last_year": 2025,
        "partial_coverage": True,
        "delisted": False,
        "floats": {"2025": 6e9},
    }
    assert prices.targets({"entries": [entry]})[0][3:] == (2016, 2025)


def test_shared_filename_prefix_goes_to_review():
    listing = _listing("ETE", "2006-02-03", "2018-10-18")
    matched = {1: [bridge.Match(listing, "filing_name", 0.85)], 2: []}
    _demote_shared_prefix(
        matched, {1: {"filing_symbols": ["ETE"]}, 2: {"filing_symbols": ["ETE"]}}
    )
    assert not matched[1][0].accepted


def _frames(tmp_path, values):
    for year, value in values.items():
        row = {
            "cik": 1,
            "entityName": "X",
            "val": value,
            "end": f"{year}-06-30",
            "accn": str(year),
        }
        (tmp_path / f"CY{year}Q2I.json").write_text(json.dumps({"data": [row]}))


def _sheets(values):
    return {1: [(f"{year}-12-31", v) for year, v in values.items()]}


def _load(tmp_path, floats, assets=None):
    _frames(tmp_path, floats)
    filers, dropped = frames.load_filers(tmp_path, _sheets(assets) if assets else None)
    return filers.get(1), dropped


def test_consecutive_thousandfold_errors_are_rescaled(tmp_path):
    floats = {2017: 1.02e9, 2018: 1.78e9, 2019: 3.17e12, 2020: 3.65e12, 2021: 4.84e12}
    filer, dropped = _load(tmp_path, floats, {2018: 1e9, 2019: 1.4e9, 2021: 1.6e9})
    assert dropped == 0 and filer.later_checked == 0
    assert [filer.floats[y] for y in (2019, 2020, 2021)] == [3.17e9, 3.65e9, 4.84e9]
    assert filer.rescaled[0] == ("2019-06-30", 3.17e12)


def test_bank_error_below_the_asset_multiple_is_caught_by_neighbours(tmp_path):
    filer, _ = _load(tmp_path, {2018: 1e8, 2019: 8.7e10}, {2018: 2e9, 2019: 2.2e9})
    assert filer.floats[2019] == 8.7e7


def test_first_years_wrong_are_judged_by_later_years_and_counted(tmp_path):
    filer, _ = _load(tmp_path, {2018: 8.7e10, 2019: 1e8, 2020: 1.1e8}, {2018: 2e9})
    assert filer.floats[2018] == 8.7e7 and filer.later_checked == 1


def test_error_with_no_consistent_scale_is_dropped(tmp_path):
    filer, dropped = _load(tmp_path, {2018: 1e9, 2019: 5e17}, {2018: 2e9})
    assert dropped == 1 and filer.floats == {2018: 1e9}


def test_real_growth_and_small_errors_are_left_alone(tmp_path):
    floats = {2018: 1e7, 2019: 6e10, 2020: 7e10}
    filer, dropped = _load(tmp_path, floats, {2018: 1.8e10, 2019: 1.9e10})
    assert dropped == 0 and not filer.rescaled and filer.floats[2019] == 6e10


def test_unit_filter_without_asset_data(tmp_path):
    filer, dropped = _load(tmp_path, {2018: 2e9, 2019: 2.2e12, 2020: 2.4e9})
    assert dropped == 0 and filer.floats[2019] == 2.2e9
    assert (
        _load(tmp_path, {2018: 2e9, 2019: 2.2e10, 2020: 2.4e9})[0].floats[2019]
        == 2.2e10
    )


def test_reused_symbol_uses_the_listing_the_form_25_dates():
    listings = _listings(
        _listing("MON", "2000-10-18", "2018-06-07"),
        _listing("MON", "2000-01-03", "2022-09-30"),
    )
    filer, hint = _filer("MONSANTO CO", 2012, 2017), {"filing_symbols": ["MON"]}
    # the newer holder's rows replace the older ones at Tiingo, so neither date helps
    for delisted in ("2018-06-07", "2010-01-01"):
        found = _match(filer, listings, hint=hint, events={"delistings": [delisted]})
        assert not found[0].accepted
    found = _match(filer, listings, hint=hint, events={"delistings": ["2018-06-07"]})
    assert (
        found[0].listing.end == dt.date(2018, 6, 7) and "later listing" in found[0].note
    )


def test_current_company_takes_the_live_listing_of_a_shared_symbol():
    listings = _listings(
        _listing("COHR", "1990-03-26", "2022-07-01"),
        _listing("COHR", "1990-03-26", "2026-12-31"),
    )
    found = _match(_filer("COHERENT CORP.", 2012, 2025), listings, {1: ["COHR"]})
    assert found[0].accepted and found[0].listing.end == AS_OF


def test_tracking_stock_goes_to_review(monkeypatch):
    monkeypatch.setattr(bridge.config, "TRACKING_STOCK_CIKS", {1})
    listings = _listings(_listing("FWONA", "2013-01-02", "2026-12-31"))
    found = _match(_filer("LIBERTY MEDIA CORP", 2013, 2025), listings, {1: ["FWONA"]})
    assert not found[0].accepted and "tracking stock" in found[0].note


def test_evidence_reads_recent_and_older_filing_pages():
    page = {"form": ["25-NSE", "10-K"], "filingDate": ["2018-11-27", "2018-02-01"]}
    older = {"form": ["8-A12B"], "filingDate": ["2001-06-01"]}
    submissions = {
        "sic": "3728",
        "formerNames": [{"name": "OLD", "to": "2001-06-15T00:00:00.000Z"}],
        "filings": {"recent": page},
    }
    assert sources.evidence(submissions, [older]) == {
        "sic": "3728",
        "renames": ["2001-06-15"],
        "delistings": ["2018-11-27"],
        "registrations": ["2001-06-01"],
    }


def test_a_note_listed_after_a_preferred_is_not_the_stock():
    listings = _listings(_listing("ATHS", "2024-03-01", "2026-12-31"))
    events = {"registrations": ["2024-03-01"]}
    current = {1: ["ATH-PA", "ATHS"]}
    found = _match(
        _filer("ATHENE HOLDING LTD", 2017, 2021), listings, current, events=events
    )
    assert not any(m.accepted for m in found)


def test_millionfold_errors_and_growth_are_rescaled(tmp_path):
    floats = {
        2014: 3e7,
        2015: 3e7,
        2016: 9e7,
        2018: 9.2e8,
        2019: 1.2e9,
        2020: 1.5e9,
        2021: 2.8e12,
        2022: 6.6e15,
    }
    filer, dropped = _load(tmp_path, floats, {2019: 1.2e9, 2021: 2e9})
    assert dropped == 0
    assert (filer.floats[2021], filer.floats[2022]) == (2.8e9, 6.6e9)
