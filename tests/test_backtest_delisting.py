import numpy as np
import pandas as pd
import pytest

from backtest import delisting, outcomes, run, select
from domain.policy_screen import load_config

DAYS = pd.bdate_range("2014-01-01", "2019-12-31")
MARKET = pd.Series(100 * 1.0005 ** np.arange(len(DAYS)), index=DAYS)
LAST = pd.Timestamp("2016-06-30")  # mid-window for year-end 2015


def _dead(level: float = 50.0, final: float | None = None) -> pd.Series:
    s = pd.Series(level, index=DAYS[DAYS <= LAST])
    if final is not None:
        s.iloc[-1] = final
    return s


def _expected(s: pd.Series, haircut: float, cash: bool = False) -> float:
    exit_day = DAYS[DAYS > pd.Timestamp("2018-12-31")][0]
    entry = s[DAYS[DAYS > pd.Timestamp("2015-12-31")][0]]
    grown = 1.0 if cash else MARKET[exit_day] / MARKET[LAST]
    return s.iloc[-1] * (1 - haircut) * grown / entry - 1


@pytest.mark.parametrize("haircut,cash", [(0.0, False), (0.3, False), (1.0, False), (0.3, True)])
def test_a_name_delisted_mid_window_ends_in_the_market_or_cash(haircut, cash):
    s = _dead(final=60.0)
    got = outcomes.forward_return(s, 2015, 3, MARKET, haircut, cash)
    assert got == pytest.approx(_expected(s, haircut, cash))
    value = outcomes.settled(s, MARKET, haircut, cash)
    assert value.index[-1] == DAYS[-1]
    assert value.iloc[-1] == pytest.approx(60 * (1 - haircut) * (1 if cash else MARKET.iloc[-1] / MARKET[LAST]))


def test_a_live_series_and_an_unfinished_window_are_unchanged():
    live = pd.Series(np.linspace(10, 20, len(DAYS)), index=DAYS)
    assert outcomes.forward_return(live, 2015, 3, MARKET, 0.3) == outcomes.forward_return(live, 2015, 3)
    assert np.isnan(outcomes.forward_return(_dead(), 2018, 3, MARKET, 0.3))
    assert np.isnan(outcomes.forward_return(_dead(), 2016, 1, MARKET, 0.3))  # gone before that year-end


def test_dead_name_stays_in_the_denominator_of_its_cohort():
    px_adj = pd.DataFrame({"DEAD": _dead(final=20.0), "LIVE": pd.Series(10.0, index=DAYS), "VTI": MARKET})
    panel = pd.DataFrame({"ticker": ["DEAD", "LIVE"], "year": 2015})
    gone = delisting.find({"adj": px_adj, "close": px_adj}, "VTI", {"DEAD": {}, "LIVE": {}})
    assert list(gone) == ["DEAD"] and gone["DEAD"].performance
    got, values = select.with_returns(panel, {"adj": px_adj}, gone)
    dead = got["ret_3y"].iloc[0]
    assert dead == pytest.approx(_expected(px_adj["DEAD"].dropna(), 0.3))
    held = pd.DataFrame({"all": [True, True]})
    row = select.yearly_scores(got, held).iloc[0]
    assert row["n"] == 2 and row["excess"] == pytest.approx((dead + 0.0) / 2 - got["vti_3y"].iloc[0])
    monthly = select.monthly_excess(got, held, values)
    vti = values["VTI"].resample("ME").last().pct_change()
    # June books the last price; July the 30% haircut plus that stretch of VTI
    assert monthly.loc["2016-06-30", "all"] == pytest.approx((20 / 50 - 1 + 0.0) / 2 - vti["2016-06-30"])
    july = 0.7 * MARKET["2016-07-29"] / MARKET[LAST] - 1
    assert monthly.loc["2016-07-31", "all"] == pytest.approx((july + 0.0) / 2 - vti["2016-07-31"])


def test_stage1_rows_keep_a_delisted_name_and_record_why():
    counts = [{"end": "2015-10-20", "val": 1e9, "filed": "2015-10-25"}]
    facts = {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": counts}}}}}
    frame = pd.DataFrame({"X": _dead(), "VTI": MARKET})
    px = {"close": frame, "adj": frame, "splits": frame * 0}
    log: list[dict] = []

    rows = run.company_rows({"ticker": "X", "cik": 1}, facts, px, [2015], load_config(), log)
    assert rows[0]["ret_3y"] == pytest.approx(_expected(_dead(), 0.0))  # a flat price is a merger
    note = next(e for e in log if e["kind"] == "delisted")
    assert note["reason"].startswith("merger or acquisition: no performance signal")


@pytest.mark.parametrize(
    "kwargs,sign",
    [
        ({"ticker": "ABCDQ"}, "Q suffix"),
        ({"ticker": "ABC", "symbol": "ABCQ"}, "Q suffix"),
        ({"ticker": "ABC", "exchange": "PINK"}, "moved to PINK"),
        ({"ticker": "ABC", "close": _dead(0.5)}, "below $1"),
        ({"ticker": "ABC", "adj": pd.concat([_dead()[:-1], pd.Series([10.0], index=[LAST])])}, "fell 80%"),
    ],
)
def test_performance_signals(kwargs, sign):
    got = delisting.classify(**{"adj": _dead(), **kwargs})
    assert got.performance and sign in got.evidence and got.haircut() == delisting.PERFORMANCE_HAIRCUT


def test_no_signal_is_a_merger_and_an_ordinary_q_ticker_is_not_bankrupt():
    for ticker in ("ABC", "NDAQ"):
        got = delisting.classify(ticker, _dead())
        assert not got.performance and got.haircut(1.0) == 0.0


def test_paths_are_counted_and_unclassified_ones_can_take_the_haircut():
    gone = {
        "A": delisting.classify("ABCDQ", _dead(0.5)),
        "B": delisting.classify("ABC", _dead(), exchange="OTC"),
        "C": delisting.classify("ABC", _dead()),
    }
    assert delisting.path_counts(gone) == {
        delisting.Q_SUFFIX: 1, delisting.OFF_MARKET: 1, delisting.PENNY: 1, delisting.COLLAPSE: 0,
        delisting.UNCLASSIFIED: 1,
    }  # fmt: skip
    frame = pd.DataFrame({"C": _dead(), "VTI": MARKET})
    panel = pd.DataFrame({"ticker": ["C"], "year": 2015})
    case = select.DELISTING_CASES["unclassified also -30%, then VTI"]
    got, _ = select.with_returns(panel, {"adj": frame}, {"C": gone["C"]}, *case)
    assert got["ret_3y"].iloc[0] == pytest.approx(_expected(_dead(), 0.3))
