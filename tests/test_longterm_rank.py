"""Tests for domain.longterm_rank scoring and adapters.sec_facts annual extraction. Synthetic fixtures only."""

import math

import pytest

from adapters.sec_facts import _annual_capex, annual_metrics, split_factor
from domain.longterm_rank import WEIGHTS, percentile_ranks, rank_order, score_set


def test_weights_sum_to_100_and_groups():
    assert sum(w for w, _ in WEIGHTS.values()) == 100
    assert {m: w for m, (w, _) in WEIGHTS.items()}["roic_proxy_%"] == 15
    lower_better = {m for m, (_, s) in WEIGHTS.items() if s == -1}
    assert lower_better == {"rev_decline_yrs", "fwd_pe", "shares_chg_4y_%"}


def test_percentile_ranks_basic_and_ties():
    assert percentile_ranks([10, 20, 30, 40]) == [0.25, 0.5, 0.75, 1.0]
    # ties share the mean rank: two 5s occupy ranks 1 and 2 -> 1.5/3
    assert percentile_ranks([5, 5, 9]) == [0.5, 0.5, 1.0]


def test_percentile_ranks_ignore_missing_in_denominator():
    out = percentile_ranks([1, None, float("nan"), 3])
    assert out[0] == 0.5 and out[3] == 1.0
    assert out[1] is None and out[2] is None


def _set(**per_ticker):
    return per_ticker


def test_score_higher_is_better_and_sign_flip():
    # only fwd_pe (lower better, weight 5) and opm_avg_% (higher better, weight 10) differ
    m = {
        "LOWPE": {"fwd_pe": 10, "opm_avg_%": 10},
        "HIGHPE": {"fwd_pe": 40, "opm_avg_%": 30},
    }
    s = score_set(m)
    # every other metric is missing for both -> 0.5 x remaining weight (85) = 42.5
    assert s["LOWPE"] == pytest.approx(42.5 + 5 * 1.0 + 10 * 0.5)
    assert s["HIGHPE"] == pytest.approx(42.5 + 5 * 0.5 + 10 * 1.0)


def test_missing_metric_counts_as_neutral():
    s = score_set({"A": {}, "B": {}})
    assert s == {"A": 50.0, "B": 50.0}


def test_nan_equals_none():
    a = score_set({"X": {"opm_avg_%": math.nan}, "Y": {"opm_avg_%": 5}})
    b = score_set({"X": {"opm_avg_%": None}, "Y": {"opm_avg_%": 5}})
    assert a == b


def test_best_in_every_metric_scores_100_with_two_names():
    best = {m: (1 if s == 1 else -1) for m, (_, s) in WEIGHTS.items()}
    worst = {m: (0 if s == 1 else 1) for m, (_, s) in WEIGHTS.items()}
    s = score_set({"BEST": {**best, "x": 1}, "WORST": worst})
    assert s["BEST"] == 100.0
    assert s["WORST"] == 50.0  # percentile rank of the lower of two is 1/2


def test_rank_order_one_is_best_with_shared_ties():
    assert rank_order({"A": 70.0, "B": 80.0, "C": 70.0, "D": 10.0}) == {"B": 1, "A": 2, "C": 2, "D": 4}


# ---- annual extraction -----------------------------------------------------


def _flow(tag, vals, unit="USD", form="10-K", filed_year_offset=1):
    rows = [
        {"start": f"{y}-01-01", "end": f"{y}-12-31", "val": v, "form": form, "filed": f"{y + filed_year_offset}-02-15"}
        for y, v in vals.items()
    ]
    return {tag: {"units": {unit: rows}}}


def _inst(tag, vals):
    rows = [{"end": f"{y}-12-31", "val": v, "form": "10-K", "filed": f"{y + 1}-02-15"} for y, v in vals.items()]
    return {tag: {"units": {"USD": rows}}}


def _gaap(**parts):
    g = {}
    for p in parts.values():
        g.update(p)
    return g


YEARS = range(2017, 2026)


def test_annual_metrics_known_values():
    rev = {y: 100.0 * 1.1 ** (y - 2017) for y in YEARS}
    g = _gaap(
        rev=_flow("Revenues", rev),
        oi=_flow("OperatingIncomeLoss", {y: v * 0.2 for y, v in rev.items()}),
        ni=_flow("NetIncomeLoss", {y: v * 0.1 for y, v in rev.items()}),
        ocf=_flow("NetCashProvidedByUsedInOperatingActivities", {y: v * 0.3 for y, v in rev.items()}),
        capex=_flow("PaymentsToAcquirePropertyPlantAndEquipment", {y: v * 0.1 for y, v in rev.items()}),
        eq=_inst("StockholdersEquity", {2025: 300.0}),
        debt=_inst("LongTermDebtNoncurrent", {2025: 100.0}),
    )
    m, _ = annual_metrics(g)
    assert m["rev_cagr_5y_%"] == 10.0
    assert m["rev_decline_yrs"] == 0
    assert m["opm_avg_%"] == 20.0 and m["opm_min_%"] == 20.0
    assert m["fcf_margin_avg_%"] == 20.0
    assert m["fcf_conversion"] == 2.0  # FCF 0.2 of revenue / NI 0.1 of revenue
    # latest OI = 0.2 * 100 * 1.1**8 ; ROIC proxy = OI * 0.79 / (300 + 100)
    assert m["roic_proxy_%"] == pytest.approx(100 * 0.2 * 100 * 1.1**8 * 0.79 / 400, abs=0.05)
    assert m["shares_chg_4y_%"] is None  # no share facts


def test_annual_ignores_10q_and_short_durations_and_latest_filed_wins():
    rows = [
        {"start": "2024-01-01", "end": "2024-12-31", "val": 100, "form": "10-K", "filed": "2025-02-01"},
        {"start": "2024-01-01", "end": "2024-12-31", "val": 110, "form": "10-K", "filed": "2026-02-01"},  # restated
        {"start": "2024-01-01", "end": "2024-12-31", "val": 999, "form": "10-Q", "filed": "2026-06-01"},
        {"start": "2024-10-01", "end": "2024-12-31", "val": 5, "form": "10-K", "filed": "2027-01-01"},
    ]
    from adapters.sec_facts import _annual

    assert _annual({"Revenues": {"units": {"USD": rows}}}, ["Revenues"]) == {"2024-12": (110.0, "2026-02-01")}


def test_pretax_fallback_only_for_missing_operating_income():
    rev = {y: 100.0 for y in YEARS}
    g = _gaap(
        rev=_flow("Revenues", rev),
        oi=_flow("OperatingIncomeLoss", {2025: 50.0}),
        pre=_flow("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", {y: 20.0 for y in YEARS}),
    )
    m, notes = annual_metrics(g)
    assert m["opm_min_%"] == 20.0 and m["opm_avg_%"] == pytest.approx((20 * 8 + 50) / 9, abs=0.05)
    assert any("pre-tax" in n for n in notes)


def test_capex_prefers_most_recent_tag_and_fills_older_years():
    g = _gaap(
        old=_flow("PaymentsToAcquirePropertyPlantAndEquipment", {2019: 1.0, 2020: 2.0}),
        new=_flow("PaymentsToAcquireOtherPropertyPlantAndEquipment", {2020: 7.0, 2021: 8.0}),
    )
    out = {k: v[0] for k, v in _annual_capex(g).items()}
    assert out == {"2019-12": 1.0, "2020-12": 7.0, "2021-12": 8.0}


def test_decline_years_counted():
    rev = dict(zip(YEARS, [100, 90, 95, 80, 90, 100, 110, 105, 120], strict=True))
    m, _ = annual_metrics(_flow("Revenues", rev))
    assert m["rev_decline_yrs"] == 3


def test_shares_change_adjusts_for_split_after_old_filing():
    sh = {y: float(v) for y, v in zip(range(2021, 2026), [100, 100, 100, 1000, 1100], strict=True)}
    g = _flow("Revenues", {y: 100.0 for y in YEARS}) | _flow("WeightedAverageNumberOfDilutedSharesOutstanding", sh, unit="shares")
    raw, _ = annual_metrics(g)
    assert raw["shares_chg_4y_%"] == 1000.0  # naive: wrong across a split
    adj, _ = annual_metrics(g, splits=[("2024-06-01", 10.0)])
    assert adj["shares_chg_4y_%"] == 10.0  # 1100 vs 100 x 10


def test_split_factor_window():
    sp = [("2022-01-01", 2.0), ("2024-01-01", 3.0)]
    assert split_factor("2021-06-01", "2025-01-01", sp) == 6.0
    assert split_factor("2022-06-01", "2025-01-01", sp) == 3.0
    assert split_factor("2025-01-01", "2026-01-01", sp) == 1.0


# --- CR-10: paced, counted Yahoo calls; failures noted ----------------------------------------

def test_rank_yahoo_calls_are_paced_and_failures_are_noted(monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from orchestration import longterm_rank as lr
    from orchestration import policy_screen as ps

    labels = []

    def fake_call(label, fn):
        labels.append(label)
        if label == "rank info":
            raise RuntimeError("Too Many Requests")
        return fn()

    monkeypatch.setattr(ps, "_yahoo_call", fake_call)
    start = datetime(2016, 1, 1)
    hist = [(start + timedelta(days=i), 100.0 if i != 500 else 40.0) for i in range(3700)]
    monkeypatch.setitem(ps._HISTORY, "AAA", hist)
    import sys

    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=lambda t: SimpleNamespace(splits={}, info={}, quarterly_cashflow=None)))
    monkeypatch.setattr(lr, "get_annual_metrics", lambda t, s: ({"opm_avg_%": 30.0}, ["fiscal years"], "SEC XBRL"))
    out = lr.fetch_rank_metrics("AAA")
    assert "rank history" not in labels  # the batched 11y history is reused
    assert labels == ["rank info", "rank splits"]
    assert out["notes"][0].startswith("market inputs unavailable (valuation)")
    assert out["metrics"]["maxdd_10y_%"] == -60.0 and out["metrics"]["fwd_pe"] is None
