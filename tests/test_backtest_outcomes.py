import numpy as np
import pandas as pd

from backtest import outcomes


def test_forward_return_enters_after_year_end():
    idx = pd.to_datetime(["2015-12-31", "2016-01-04", "2016-12-30", "2017-01-04"])
    s = pd.Series([1.0, 10.0, 15.0, 20.0], index=idx)
    assert outcomes.forward_return(s, 2015, 1) == 1.0
    assert np.isnan(outcomes.forward_return(s, 2015, 3))


def test_per_year_cohorts_exclude_unknown_and_count_winners():
    panel = pd.DataFrame(
        {
            "year": [2015] * 4,
            "R": ["PASS", "FAIL", "FAIL", "UNKNOWN"],
            "ret_1y": [0.2, -0.5, 0.1, 9.0],
            "ret_3y": [0.2, -0.5, 3.0, 9.0],
            "vti_1y": 0.05,
            "vti_3y": 0.1,
        }
    )
    panel["winner"] = outcomes.mark_winners(panel)
    row = outcomes.per_year(panel, ["R"]).iloc[0]
    assert (row["n_pass"], row["n_fail"], row["n_unknown"]) == (1, 2, 1)
    assert round(row["spread_1y"], 4) == 0.4
    assert row["fail_1y_blowup_rate"] == 0.5
    assert (row["winners_failed"], row["winners_decided"], row["winners_undecided"]) == (0, 0, 1)


def test_bootstrap_ci_brackets_mean_and_skips_nan():
    mean, lo, hi, n = outcomes.bootstrap_ci([0.1, -0.1, 0.3, np.nan])
    assert n == 3 and lo <= mean <= hi
    assert np.isnan(outcomes.bootstrap_ci([0.1])[1])
    assert outcomes.bootstrap_ci([1.0] * 6, block=3)[:3] == (1.0, 1.0, 1.0)
