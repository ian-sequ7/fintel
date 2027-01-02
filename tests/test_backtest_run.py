import pandas as pd

from backtest import run


def test_company_rows_uses_only_what_was_known_at_year_end(monkeypatch):
    seen = {}

    def fake_evaluate(ticker, pit, cik, as_of, prices, cap, splits, sector, cfg):
        seen.update(pit=pit, prices=prices, cap=cap, splits=splits)
        return {}

    monkeypatch.setattr(run.rules, "evaluate", fake_evaluate)
    counts = [
        {"end": "2015-10-20", "val": 1e9, "filed": "2015-10-25"},
        {"end": "2016-01-20", "val": 9e9, "filed": "2016-01-25"},  # filed after the year-end
    ]
    facts = {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": counts}}}}}
    idx = pd.to_datetime(["2015-12-30", "2015-12-31", "2016-01-04", "2017-01-04"])
    # Yahoo's close is already divided by the 4:1 split of 2016: 25 means 100 was traded.
    px = {
        "close": pd.DataFrame({"X": [24.0, 25.0, 30.0, 40.0]}, index=idx),
        "adj": pd.DataFrame({"X": [23.0, 24.0, 29.0, 39.0]}, index=idx),
        "splits": pd.DataFrame({"X": [0.0, 0.0, 4.0, 0.0]}, index=idx),
    }
    rows = run.company_rows({"ticker": "X", "cik": 1}, facts, px, [2015], {}, [])

    assert seen["cap"] == rows[0]["market_cap"] == 100 * 1e9
    assert [v for _, v in seen["prices"]] == [23.0, 24.0]
    assert seen["splits"] == []
    assert len(seen["pit"]["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]) == 1
    assert rows[0]["ret_1y"] == 39.0 / 29.0 - 1
