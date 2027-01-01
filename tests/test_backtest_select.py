import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from backtest import factors, funds, outcomes, overfit, select
from domain.policy_screen import FAIL, PASS, UNKNOWN, load_config


def _panel(years=range(2012, 2021), names=40, seed=1) -> pd.DataFrame:
    """A random prepared-input panel carrying every column the registry reads."""
    rng = np.random.default_rng(seed)
    rows = len(years) * names
    statuses = lambda: rng.choice([PASS, FAIL], rows, p=[0.7, 0.3])  # noqa: E731
    p = pd.DataFrame({"year": np.repeat(list(years), names), "ticker": [f"T{i}" for i in range(names)] * len(years)})
    for c in ("D2_5y", "D2_10y", "G2_cur", "G2_alt", "composite_cur", "composite_new"):
        p[c] = statuses()
    for code, cutoffs in (("G1", factors.G1_CUTOFFS), ("G3", factors.G3_CUTOFFS), ("G5", factors.G5_CUTOFFS)):
        for c in cutoffs:
            p[f"{code}@{c}"] = statuses()
    numeric = set(select.LEGS) | {
        "dd10",
        "g1_cagr",
        "share_cagr",
        "value_mom",
        "div_raises",
        "div_yield",
        "div100",
        "div_paid_years",
        "gp_assets",
    }
    for c in sorted(numeric):
        p[c] = rng.uniform(0, 1, rows)
    p["fin"], p["sector"] = False, "technology"
    p["ret_3y"], p["vti_3y"] = rng.normal(0.3, 0.6, rows), 0.3
    return p


def _decide(panel, year):
    panel = select.prepare(panel)
    cfgs = select.configs()
    held, details = select.holdings(panel, cfgs)
    yearly = select.yearly_scores(panel, held)
    pick = select.select_year(yearly, [c.name for c in cfgs], year)
    at = panel["year"] == year
    return pick, held[at], {k: v for k, v in details.items() if k[1] == year}


def test_selection_never_reads_outcomes_ending_after_the_decision():
    clean = _panel()
    poisoned = clean.copy()
    after = poisoned["year"] > 2019 - select.LAG
    rng = np.random.default_rng(7)
    poisoned.loc[after, "ret_3y"] = rng.choice([-0.99, 25.0], after.sum()) * rng.uniform(0.5, 1, after.sum())
    pick_a, held_a, details_a = _decide(clean, 2019)
    pick_b, held_b, details_b = _decide(poisoned, 2019)
    assert pick_a == pick_b and details_a == details_b
    pd.testing.assert_frame_equal(held_a, held_b)
    # the guard is not vacuous: the last admissible year does move the training score
    changed = clean.copy()
    changed.loc[changed["year"] == 2019 - select.LAG, "ret_3y"] += 1.0
    assert _decide(changed, 2019)[0][1] != pick_a[1]


def test_no_pick_before_enough_training_years():
    yearly = pd.DataFrame(
        {"config": "a", "year": [2012, 2013, 2014], "n": 20, "score": [0.1, 0.2, 0.3]},
    )
    assert select.select_year(yearly, ["a"], 2016) is None  # only 2012 and 2013 have finished
    assert select.select_year(yearly, ["a"], 2017) == ("a", pytest.approx(0.2))


def test_a_configuration_with_too_few_names_cannot_be_selected():
    yearly = pd.DataFrame(
        {"config": ["big"] * 3 + ["tiny"] * 3, "year": [2012, 2013, 2014] * 2,
         "n": [20] * 3 + [20, 2, 20], "score": [0.0] * 3 + [9.0] * 3}
    )  # fmt: skip
    assert select.select_year(yearly, ["big", "tiny"], 2017)[0] == "big"


def test_pbo_on_known_cases():
    # each configuration wins only in the half it was picked on: the in-sample best is always last
    assert overfit.pbo(np.array([[1.0, 0.0], [0.0, 1.0]]), splits=2, metric="mean")[0] == 1.0
    # one configuration is better everywhere
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 0.01, (160, 10))
    noise[:, 3] += 0.05
    assert overfit.pbo(noise, splits=8)[0] == 0.0
    with pytest.raises(ValueError):
        overfit.pbo(noise, splits=7)


def test_pbo_sharpe_matches_direct_computation():
    r = np.random.default_rng(2).normal(0, 1, (40, 5))
    logits = overfit.pbo(r, splits=2)[1]
    first, second = r[:20], r[20:]
    for inside, outside, got in ((first, second, logits[0]), (second, first, logits[1])):
        best = np.argmax(inside.mean(0) / inside.std(0))
        rank = 1 + np.argsort(np.argsort(outside.mean(0) / outside.std(0)))[best]
        assert got == pytest.approx(math.log(rank / 6 / (1 - rank / 6)))


def test_deflated_sharpe_matches_the_paper_example():
    """Bailey and Lopez de Prado (2014): annualized SR 2.5 over 1250 days, skew -3, kurtosis 10,
    variance of annualized SR across trials 0.5: DSR 0.9004 after 100 trials, 0.9505 after 46."""
    sr, variance = 2.5 / math.sqrt(250), 0.5 / 250
    for trials, expected in ((100, 0.9004), (46, 0.9505)):
        hurdle = overfit.expected_max_sharpe(variance, trials)
        assert overfit.deflated_sharpe(sr, -3, 10, 1250, hurdle) == pytest.approx(expected, abs=5e-5)


def test_cutoff_grids_are_fixed():
    assert {r.name: r.cutoffs for r in factors.REGISTRY} == {
        "D2_history": (4.9, 9.9),
        "D3_drawdown": (-0.50, -0.60, -0.70),
        "G1_quarter_growth": (0.10, 0.15, 0.20),
        "G1_ttm_growth": ((0.07, 0.05), (0.10, 0.07), (0.15, 0.10)),
        "G2_profit": ("quarter", "ttm"),
        "G3_sbc": (0.05, 0.10, 0.15),
        "G3_share_cagr": (0.0, 0.01, 0.02),
        "G5_debt": (1.5, 2.5, 3.5),
        "G4_fcf_yield": (0.03, 0.04, 0.05),
        "GP_A": (0.30, 0.50, 0.70),
        "GP_A_ttm": (0.30, 0.50, 0.70),
        "momentum_12_1": (0.30, 0.50, 0.70),
        "low_vol_12m": (0.30, 0.50, 0.70),
        "low_beta_60m": (0.30, 0.50, 0.70),
        "dividend_streak": (5, 10),
        "piotroski_F": (7, 8),
        "piotroski_value": (7, 8),
        "magic_formula": (30, 50),
        "book_to_market": (0.70, 0.80),
        "value_momentum": (0.70, 0.80),
        "op_profitability": (0.70, 0.80),
        "qmj_profitability": (0.70, 0.80),
        "msci_momentum": (0.70, 0.80),
        "msci_quality": (0.70, 0.80),
        "dividend_growers": (0.15, 0.25),
        "vanguard_momentum": (0.70, 0.80),
        "crsp_value": (0.70, 0.80),
        "dividend_100": (100, 200),
    }
    assert all(2 <= len(r.cutoffs) <= 4 for r in factors.REGISTRY)


def test_every_rule_carries_its_evidence_label():
    assert set(funds.EVIDENCE) == {r.name for r in factors.REGISTRY}


def test_dividend_record_counts_payment_years_and_growth():
    annual = pd.Series({2009: 0.0, 2010: 1.0, 2011: 1.0, 2012: 1.0, 2013: 1.0, 2014: 1.0, 2015: 2.0})
    years, growth = factors.dividend_record(annual, 2015)
    assert years == 6 and growth == pytest.approx(2 ** (1 / 5) - 1)
    assert factors.dividend_record(annual, 2009)[0] == 0


def test_fitted_weights_fall_back_to_equal_weight():
    equal = {leg: 1 / len(select.LEGS) for leg in select.LEGS}
    nothing = select.prepare(_panel()).iloc[0:0]
    for kind in ("equal", "chosen", "shrunk"):
        assert select.leg_weights(nothing, kind) == equal
    losers = select.prepare(_panel())
    losers["ret_3y"] = 0.1  # no leg beats holding everything
    assert select.leg_weights(losers, "chosen") == equal == select.leg_weights(losers, "shrunk")
    real = select.leg_weights(select.prepare(_panel()), "shrunk")
    assert sum(real.values()) == pytest.approx(1) and min(real.values()) >= select.SHRINK / len(select.LEGS) - 1e-12


def test_percentile_rules_keep_unknown_apart_from_fail():
    p = pd.DataFrame({"year": [2015] * 5, "mom": [0.1, 0.2, 0.3, 0.4, np.nan]})
    rule = next(r for r in factors.REGISTRY if r.name == "momentum_12_1")
    assert list(rule.passes(p, 0.50)) == [FAIL, FAIL, PASS, PASS, UNKNOWN]


def _daily(values_by_year):
    index, values = [], []
    for year, value in values_by_year.items():
        days = pd.bdate_range(f"{year}-01-02", f"{year}-12-31")
        index += list(days)
        values += [value] * len(days)
    return pd.Series(values, index=pd.DatetimeIndex(index), dtype=float)


def test_dividend_streak_counts_years_implied_by_adj_over_close():
    close = _daily({y: 100.0 for y in range(2010, 2016)})
    adj = close.copy()
    for year, paid in {2010: 1.0, 2011: 2.0, 2012: 1.5, 2013: 1.5, 2014: 1.6, 2015: 1.7}.items():
        ex = close[str(year)].index[100]
        adj[adj.index < ex] *= 1 - paid / 100
    assert factors.dividend_streak(adj, close, pd.Timestamp("2015-12-31").date()) == 3  # 2012 cut
    assert factors.dividend_streak(adj, close, pd.Timestamp("2015-12-31").date(), raised=True) == 2
    assert factors.dividend_streak(close, close, pd.Timestamp("2015-12-31").date()) == 0


def test_momentum_skips_the_last_month():
    adj = _daily({2014: 10.0, 2015: 20.0})
    adj["2015-12-01":] = 1000.0
    assert factors.momentum_12_1(adj, pd.Timestamp("2015-12-31").date()) == pytest.approx(1.0)


def test_fund_values_need_a_recent_annual_report():
    assert funds.annual_values({}, None, 1e10, pd.Timestamp("2015-12-31").date(), []) == {}


def test_pbo_ignores_configurations_ineligible_in_sample():
    # column 0 is best everywhere but is never eligible; of the rest, column 1 is best everywhere
    returns = np.tile([9.0, 2.0, 1.0, 0.0], (8, 1))
    eligible = np.ones(returns.shape, dtype=bool)
    eligible[:, 0] = False
    value, logits = overfit.pbo(returns, splits=4, metric="mean", eligible=eligible)
    assert value == 0.0 and logits == pytest.approx(np.full(6, math.log(3)))  # rank 3 of 3
    eligible[:] = False
    assert math.isnan(overfit.pbo(returns, splits=4, metric="mean", eligible=eligible)[0])


def test_verdict_never_says_no_to_a_lead():
    assert select.verdict(0.02, -0.01, 0.4, 0.99) == "can't tell"
    assert select.verdict(0.02, 0.01, 0.6, 0.99) == "can't tell"
    assert select.verdict(0.02, 0.01, 0.4, 0.5) == "can't tell"
    assert select.verdict(0.02, 0.01, 0.4, 0.99) == "yes"
    assert select.verdict(-0.02, -0.05, 0.4, 0.99) == "no"


def test_a_training_window_closes_on_the_entry_day_of_the_decision():
    days = pd.bdate_range("2012-01-02", "2027-01-29")
    days = days[~((days.month == 1) & (days.day == 1))]  # the entry day moves between the 2nd and 4th
    prices = pd.Series(np.arange(1.0, len(days) + 1), index=days)
    for decision in range(2018, 2025):
        entry = days[days > pd.Timestamp(decision, 12, 31)][0]
        year = decision - select.LAG
        got = outcomes.forward_return(prices, year, 3)
        start = prices[prices.index > pd.Timestamp(year, 12, 31)].iloc[0]
        assert got == pytest.approx(prices[entry] / start - 1)
        # nothing after the entry day of the decision is read
        assert outcomes.forward_return(prices[:entry], year, 3) == got
    assert math.isnan(outcomes.forward_return(prices[:"2018-12-31"], 2015, 3))


def _facts(scale: float) -> dict:
    """Ten-plus years of quarterly and 10-K facts, each filed the February or month after."""
    flows = {
        "Revenues": 100, "CostOfRevenue": 40, "GrossProfit": 60, "OperatingIncomeLoss": 25, "NetIncomeLoss": 18,
        "NetCashProvidedByUsedInOperatingActivities": 24, "PaymentsToAcquirePropertyPlantAndEquipment": 6,
        "ShareBasedCompensation": 3, "DepreciationDepletionAndAmortization": 5,
        "SellingGeneralAndAdministrativeExpense": 15, "InterestExpense": 2,
    }  # fmt: skip
    stocks = {
        "Assets": 500, "StockholdersEquity": 250, "AssetsCurrent": 180, "LiabilitiesCurrent": 90,
        "LongTermDebtNoncurrent": 80, "LongTermDebtCurrent": 10, "ShortTermBorrowings": 5,
        "CashAndCashEquivalentsAtCarryingValue": 60, "ShortTermInvestments": 20,
        "PropertyPlantAndEquipmentNet": 150,
    }  # fmt: skip
    gaap: dict = {}
    shares = "WeightedAverageNumberOfDilutedSharesOutstanding"
    for year in range(2005, 2019):
        grow = scale * 1.08 ** (year - 2005)
        spans = [("01-01", "03-31"), ("04-01", "06-30"), ("07-01", "09-30"), ("10-01", "12-31")]
        periods = [(s, e, 0.25, "10-Q", f"{year}-{e[:2]}-{e[3:]}") for s, e in spans[:3]]
        periods += [("10-01", "12-31", 0.25, "10-Q", f"{year + 1}-02-01")]
        periods += [("01-01", "12-31", 1.0, "10-K", f"{year + 1}-02-15")]
        for start, end, part, form, filed in periods:
            row = {"start": f"{year}-{start}", "end": f"{year}-{end}", "form": form, "filed": filed}
            for tag, value in flows.items():
                gaap.setdefault(tag, {}).setdefault("units", {}).setdefault("USD", []).append(
                    row | {"val": value * grow * part}
                )
            gaap.setdefault(shares, {}).setdefault("units", {}).setdefault("shares", []).append(row | {"val": 100.0})
            for tag, value in stocks.items():
                gaap.setdefault(tag, {}).setdefault("units", {}).setdefault("USD", []).append(
                    {"end": row["end"], "form": form, "filed": filed, "val": value * grow}
                )
    return {"facts": {"us-gaap": gaap}}


def test_no_factor_value_reads_prices_or_filings_after_the_decision():
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2004-01-01", "2019-12-31")
    names = ["A", "B", "VTI"]
    close = pd.DataFrame(100 * np.exp(rng.normal(0.0004, 0.01, (len(days), 3)).cumsum(axis=0)), days, names)
    ratio = pd.DataFrame(1.0, days, names)
    for year in range(2004, 2020):  # one rising dividend a year
        ex = days[days.searchsorted(pd.Timestamp(year, 6, 1))]
        ratio.loc[days < ex] *= 1 - (0.01 + 0.001 * (year - 2004))
    px = {"close": close, "adj": close * ratio, "splits": pd.DataFrame(0.0, days, names)}
    px["splits"].loc["2017-03-01", "A"] = 2.0
    facts = {1: _facts(1e9), 2: _facts(3e9)}
    companies = {"A": {"cik": 1, "sector": "technology"}, "B": {"cik": 2, "sector": None}}
    panel = pd.DataFrame({"ticker": ["A", "B"], "year": 2015, "market_cap": [2e10, 5e10], "fin": False})

    def values(px: dict, facts: dict) -> pd.DataFrame:
        return factors.add_values(panel, px, companies, facts.get, load_config())

    entry = days[days > pd.Timestamp(2015, 12, 31)][0]
    cut_px = {k: v[:entry] for k, v in px.items()}
    cut_facts = {
        cik: {"facts": {"us-gaap": {
            tag: {"units": {u: [r for r in rows if r["filed"] <= entry.date().isoformat()] for u, rows in body["units"].items()}}
            for tag, body in f["facts"]["us-gaap"].items()
        }}}
        for cik, f in facts.items()
    }  # fmt: skip
    full = values(px, facts)
    pd.testing.assert_frame_equal(full, values(cut_px, cut_facts))
    # not vacuous: the inputs are rich enough that the factor values exist
    known = [
        "mom", "mom7", "alpha_1y", "mom6_risk", "neg_vol", "neg_beta", "dd10", "div_streak", "div_raises",
        "div_yield", "bm", "f_score", "q_gpoa", "roc", "ey", "op_prof", "eps_var", "fcf_debt", "g1_q", "g1_ttm",
        "share_cagr", "magic", "msci_quality", "msci_mom", "vanguard_mom", "crsp_value",
    ]  # fmt: skip
    assert not full[known].isna().any().any(), full[known].isna().sum()
    assert values({k: v[:"2015-06-30"] for k, v in px.items()}, facts)["mom"].ne(full["mom"]).all()


def test_short_term_debt_is_summed_once_and_investments_leave_working_capital():
    x = type("X", (), {"operating_income_ttm": 25.0, "operating_income_is_pretax": False, "debt": 95.0,
                       "cash_and_st_investments": 80.0, "fcf_ttm": 18.0})()  # fmt: skip
    gaap = _facts(1.0)["facts"]["us-gaap"]
    as_of = dt.date(2006, 3, 31)  # one 10-K: FY2005, unscaled
    gaap = {t: {"units": {u: [r for r in rows if r["filed"] <= "2006-03-31"] for u, rows in b["units"].items()}}
            for t, b in gaap.items()}  # fmt: skip
    got = funds.annual_values(gaap, x, 1000.0, as_of, [])
    # working capital 180 - (60 + 20) - (90 - (10 + 5)) = 25, plus 150 of plant
    assert got["roc"] == pytest.approx(25 / 175)
    gaap["PreferredStockValue"] = {
        "units": {"USD": [{"end": "2005-12-31", "form": "10-K", "filed": "2006-02-15", "val": 30}]}
    }
    gaap["MinorityInterest"] = {
        "units": {"USD": [{"end": "2005-12-31", "form": "10-K", "filed": "2006-02-15", "val": 20}]}
    }
    assert got["ey"] == pytest.approx(25 / (1000 + 95 - 80))
    assert funds.annual_values(gaap, x, 1000.0, as_of, [])["ey"] == pytest.approx(25 / (1000 + 95 + 30 + 20 - 80))
    gaap["DebtCurrent"] = {"units": {"USD": [{"end": "2005-12-31", "form": "10-K", "filed": "2006-02-15", "val": 40}]}}
    assert funds.annual_values(gaap, x, 1000.0, as_of, [])["roc"] == pytest.approx(25 / (180 - 80 - 50 + 150))


def test_report_tables_are_well_formed_and_the_worse_pbo_governs():
    panel = _panel(years=range(2012, 2024))  # enough year-ends for 10 CSCV blocks
    days = pd.bdate_range("2011-12-01", "2024-12-31")
    names = sorted(panel["ticker"].unique()) + ["VTI"]
    steps = np.random.default_rng(5).normal(0.0003, 0.01, (len(days), len(names)))
    res = select.select(panel, pd.DataFrame(100 * np.exp(steps.cumsum(axis=0)), days, names))
    diag = res["diag"]
    assert diag["pbo"] == max(diag["pbo_score"], diag["pbo_sharpe"])
    assert diag["total_trials"] == sum(select.PRIOR_RUNS) + len(res["configs"]) == 394
    text = select.render(res, {"source": "synthetic", "name_years": len(panel), "first": 2012, "last": 2023})
    tables, rows = [], []
    for line in text.splitlines() + [""]:
        if line.startswith("|"):
            rows.append(line)
        elif rows:
            tables.append(rows)
            rows = []
    assert len(tables) >= 6
    for table in tables:
        width = table[0].count("|")
        assert [row.count("|") for row in table] == [width] * len(table), table[0]
    assert "UNKNOWN that year" in text and "Coverage of what was picked" in text
