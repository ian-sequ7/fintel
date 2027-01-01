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


def test_values_a_thousand_times_too_large_are_dropped(tmp_path):
    _frames(tmp_path, {2018: 1.8e9, 2019: 3.2e12, 2020: 3.6e12})
    filers, dropped = frames.load_filers(tmp_path, {1: 1.4e9})
    assert dropped == 2 and filers[1].floats == {2018: 1.8e9}


def test_a_value_too_small_does_not_remove_the_real_ones(tmp_path):
    _frames(tmp_path, {2018: 8.25e7, 2019: 6e10, 2020: 7e10})
    filers, dropped = frames.load_filers(tmp_path, {1: 1.8e11})
    assert dropped == 0 and filers[1].floats[2020] == 7e10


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
