import datetime as dt

from adapters.sec_facts import durations
from backtest.pit import pit_facts, shares_outstanding


def _row(val, filed, end="2016-06-30", start="2015-07-01"):
    return {"start": start, "end": end, "val": val, "filed": filed}


def _facts(taxonomy, tag, unit, rows):
    return {"facts": {taxonomy: {tag: {"units": {unit: rows}}}}}


# Shaped like MSFT: FY2016 operating income restated upward in a 2018 filing (ASC 606).
MSFT = _facts("us-gaap", "OperatingIncomeLoss", "USD", [_row(20.182e9, "2016-07-28"), _row(26.078e9, "2018-08-03")])


def _fy2016(facts):
    return durations(facts["facts"]["us-gaap"], ["OperatingIncomeLoss"])[("2015-07-01", "2016-06-30")][0]


def test_restatement_is_invisible_before_it_was_filed():
    assert _fy2016(pit_facts(MSFT, dt.date(2017, 12, 31))) == 20.182e9
    assert _fy2016(pit_facts(MSFT, dt.date(2018, 12, 31))) == 26.078e9


def test_nothing_filed_yet_leaves_no_tag_and_input_is_untouched():
    assert pit_facts(MSFT, dt.date(2016, 7, 27))["facts"] == {}
    assert _fy2016(MSFT) == 26.078e9


def test_fact_without_filing_date_is_dropped():
    facts = _facts("us-gaap", "Assets", "USD", [{"end": "2016-06-30", "val": 1}])
    assert pit_facts(facts, dt.date(2030, 1, 1))["facts"] == {}


def test_shares_prefer_dei_then_gaap_and_reject_stale():
    rows = [{"end": "2016-07-20", "val": 100, "filed": "2016-07-28"}]
    dei = _facts("dei", "EntityCommonStockSharesOutstanding", "shares", rows)
    gaap = _facts("us-gaap", "CommonStockSharesOutstanding", "shares", rows)
    assert shares_outstanding(dei, dt.date(2016, 12, 31))[2] == "dei:EntityCommonStockSharesOutstanding"
    assert shares_outstanding(gaap, dt.date(2016, 12, 31))[2] == "us-gaap:CommonStockSharesOutstanding"
    assert shares_outstanding(dei, dt.date(2018, 12, 31)) is None


def test_weighted_diluted_shares_are_last_resort_on_filing_basis():
    rows = [
        {"start": "2016-01-01", "end": "2016-09-30", "val": 90, "filed": "2016-10-25"},
        {"start": "2016-07-01", "end": "2016-09-30", "val": 100, "filed": "2016-10-25"},
    ]
    facts = _facts("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares", rows)
    assert shares_outstanding(facts, dt.date(2016, 12, 31)) == (
        100.0, "2016-10-25", "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding"
    )  # fmt: skip
