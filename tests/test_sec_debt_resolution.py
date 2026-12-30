"""G5 debt / cash resolution against real filings (audit truth-1/2/3/4/8).

Fixture values are the companyfacts values at the latest quarter end (data/cache/sec_facts,
Dec 2026) and match the balance sheets cited in the audit (sec.gov R2/R4 pages)."""

from adapters.sec_facts import _cash_at, _resolve_debt, extract
from domain.policy_screen import PASS, FAIL, ScreenInputs, gates, load_config

B = 1e9
TODAY = __import__("datetime").date(2026, 12, 30)


def _g(end, **tags):
    """us-gaap dict with one instant fact per tag at `end` (values in $B)."""
    return {t: {"units": {"USD": [{"end": end, "val": v * B, "filed": "2026-11-01"}]}} for t, v in tags.items()}


def _add(g, tag, end, val, filed="2025-11-01"):
    g.setdefault(tag, {"units": {"USD": []}})["units"]["USD"].append({"end": end, "val": val * B, "filed": filed})
    return g


def _debt(g, end):
    notes: list[str] = []
    v, _ = _resolve_debt(g, end, notes)
    return None if v is None else round(v / B, 4), notes


def test_aph_ltdaclo_total_not_assumed_zero():
    # APH: 'Long-term debt, less current portion' 17,170.1M + current 700.7M (was "debt assumed 0").
    g = _g(
        "2026-09-30",
        LongTermDebtAndCapitalLeaseObligations=17.1701,
        LongTermDebtAndCapitalLeaseObligationsCurrent=0.7007,
        LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities=17.8708,
    )
    _add(g, "LongTermDebt", "2018-03-31", 3.5)
    assert _debt(g, "2026-09-30")[0] == 17.8708


def test_panw_convertible_notes_counted():
    # PANW: short-term convertible senior notes $1,930M; noncurrent 0 (was "debt assumed 0").
    g = _g("2026-10-31", ConvertibleDebtCurrent=1.93, ConvertibleDebtNoncurrent=0.0)
    _add(g, "LongTermDebt", "2023-07-31", 1.991)
    debt, notes = _debt(g, "2026-10-31")
    assert debt == 1.93 and any("Convertible" in n for n in notes)


def test_omc_notes_not_double_counted():
    # OMC files NotesPayable (total) and LongTermNotesPayable + NotesPayableCurrent: never summed.
    g = _g(
        "2026-09-30",
        NotesPayable=9.9578,
        LongTermNotesPayable=9.3895,
        NotesPayableCurrent=0.5683,
        ShortTermBorrowings=0.0605,
    )
    _add(g, "LongTermDebt", "2025-12-31", 9.2729)
    assert _debt(g, "2026-09-30")[0] == round(9.3895 + 0.5683 + 0.0605, 4)


def test_mpc_total_debt_not_current_only():
    # MPC: was DebtCurrent only (0.128B) -> "net cash $13.5B" against ~$33B of debt.
    g = _g(
        "2026-09-30",
        DebtAndCapitalLeaseObligations=33.492,
        DebtCurrent=0.128,
        LongTermDebtAndCapitalLeaseObligations=32.894,
        LongTermDebtAndCapitalLeaseObligationsCurrent=0.128,
    )
    assert _debt(g, "2026-09-30")[0] == 33.492


def test_ph_family_current_line_includes_commercial_paper():
    # PH R4: 'Notes payable and current portion of LTD' 4,744 + 'Long-term debt' 12,734 = 17,478.
    g = _g(
        "2026-09-30",
        LongTermDebt=14.64,
        LongTermDebtAndCapitalLeaseObligations=12.734,
        LongTermDebtAndCapitalLeaseObligationsCurrent=4.744,
        DebtCurrent=1.906,
        CommercialPaper=2.8,
    )
    assert _debt(g, "2026-09-30")[0] == 17.478


def test_hpe_total_beats_double_counted_longtermdebt():
    g = _g(
        "2026-10-31",
        DebtAndCapitalLeaseObligations=18.6,
        DebtCurrent=3.645,
        ShortTermBorrowings=3.645,
        LongTermDebt=18.136,
        LongTermDebtAndCapitalLeaseObligations=15.0,
        LongTermDebtAndCapitalLeaseObligationsCurrent=2.938,
        LongTermDebtCurrent=2.938,
    )
    assert _debt(g, "2026-10-31")[0] == 18.645  # 15.0 noncurrent + 3.645 all current debt


def test_tdg_longtermdebt_current_not_added_twice():
    g = _g("2026-09-30", LongTermDebt=33.89, LongTermDebtAndCapitalLeaseObligations=33.743, LongTermDebtCurrent=0.147)
    assert _debt(g, "2026-09-30")[0] == 33.89


def test_dvn_short_term_borrowings_duplicating_current_ltd_not_added():
    # DVN 2026-09-30: STB 822 is the current-LTD line tagged twice; LongTermDebt 10,636 = 9,814 + 822.
    g = _g(
        "2026-09-30",
        LongTermDebt=10.636,
        LongTermDebtNoncurrent=9.814,
        LongTermDebtCurrent=0.822,
        CommercialPaper=0.0,
        ShortTermBorrowings=0.822,
    )
    assert _debt(g, "2026-09-30")[0] == 10.636


def test_ice_short_term_debt_tagged_twice_not_added():
    # ICE 2026-09-30: 'Short-term debt' 2,959 as both LTDC and STB; DebtLongtermAndShorttermCombinedAmount 23,304.
    g = _g(
        "2026-09-30",
        DebtLongtermAndShorttermCombinedAmount=23.304,
        LongTermDebtNoncurrent=20.345,
        LongTermDebtCurrent=2.959,
        ShortTermBorrowings=2.959,
    )
    assert _debt(g, "2026-09-30")[0] == 23.304


def test_lite_debt_not_above_combined_amount():
    # LITE 2026-09-26: LTDC 1,360.3 = STB 1,360.3; combined 1,399.6 (was 2,759.9 > total liabilities 2,701.4).
    g = _g(
        "2026-09-26",
        DebtLongtermAndShorttermCombinedAmount=1.3996,
        LongTermDebtNoncurrent=0.0393,
        LongTermDebtCurrent=1.3603,
        ShortTermBorrowings=1.3603,
        Liabilities=2.7014,
    )
    assert _debt(g, "2026-09-26")[0] == 1.3996


def test_distinct_short_term_borrowings_still_added():
    g = _g("2026-09-30", LongTermDebtNoncurrent=9.0, LongTermDebtCurrent=0.5, ShortTermBorrowings=0.7)
    assert _debt(g, "2026-09-30")[0] == 10.2


def test_longtermdebt_alone_includes_current_maturities():
    # us-gaap LongTermDebt already includes current maturities: never add LongTermDebtCurrent.
    g = _g("2026-09-30", LongTermDebt=5.7233, LongTermDebtCurrent=0.5)
    assert _debt(g, "2026-09-30")[0] == 5.7233


def test_ceg_mislabelled_total_uses_larger_pair():
    # CEG tags its noncurrent figure as DebtAndCapitalLeaseObligations; the pair is the real total.
    g = _g(
        "2026-06-30",
        DebtAndCapitalLeaseObligations=19.111,
        LongTermDebtNoncurrent=19.111,
        LongTermDebtCurrent=0.363,
        ShortTermBorrowings=5.226,
    )
    assert _debt(g, "2026-06-30")[0] == round(19.111 + 0.363 + 5.226, 4)


def test_orcl_current_notes_alone_do_not_hide_long_term_notes():
    g = _g("2026-11-30", NotesPayableCurrent=9.924, LongTermNotesAndLoans=124.927)
    _add(g, "LongTermNotesPayable", "2026-05-31", 122.342)
    assert _debt(g, "2026-11-30")[0] == round(124.927 + 9.924, 4)


def test_zero_valued_tags_mean_retired_not_unknown():
    g = _g("2026-09-30", ShortTermInvestments=1.0)
    _add(g, "OtherLongTermDebtNoncurrent", "2025-09-30", 0.0)
    debt, notes = _debt(g, "2026-09-30")
    assert debt == 0.0 and "assumed 0" in notes[0]


def test_recent_unresolvable_debt_is_unknown_not_zero():
    g = _g("2026-09-30", ShortTermInvestments=1.0)
    _add(g, "LongTermNotesPayable", "2026-06-30", 4.0)
    assert _debt(g, "2026-09-30")[0] is None


def test_klac_marketable_securities_flagged_not_silently_dropped():
    g = _g("2026-09-30", CashAndCashEquivalentsAtCarryingValue=1.53195, AvailableForSaleSecuritiesDebtSecurities=3.176)
    notes: list[str] = []
    cash = _cash_at(g, "2026-09-30", notes)
    assert round(cash / B, 5) == 1.53195  # AFS (may include noncurrent) never added
    assert any("not captured" in n for n in notes)


def test_marketable_securities_current_added():
    g = _g("2026-09-30", CashAndCashEquivalentsAtCarryingValue=1.0, MarketableSecuritiesCurrent=3.2)
    assert round(_cash_at(g, "2026-09-30", []) / B, 4) == 4.2


def _flow(tag, rows):
    return {tag: {"units": {"USD": [{"start": s, "end": e, "val": v * B, "filed": "2026-11-01", "form": "10-Q"} for s, e, v in rows]}}}


QUARTERS = [("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30"), ("2026-07-01", "2026-09-30")]


def test_pretax_fallback_flags_and_interest_ttm():
    gaap = {}
    gaap.update(_flow("Revenues", [(s, e, 7.0) for s, e in QUARTERS] + [("2025-07-01", "2025-09-30", 6.0)]))
    gaap.update(_flow("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", [(s, e, 1.2) for s, e in QUARTERS]))
    gaap.update(_flow("InterestExpenseNonoperating", [(s, e, 0.15) for s, e in QUARTERS]))
    f = extract("ETN", 1, {"facts": {"us-gaap": gaap}}, today=TODAY)
    assert f.operating_income_is_pretax
    assert round(f.interest_ttm / B, 2) == 0.6


def test_ocf_continuing_operations_tag_used_when_plain_tag_missing():
    gaap = {}
    gaap.update(_flow("Revenues", [(s, e, 1.0) for s, e in QUARTERS] + [("2025-07-01", "2025-09-30", 0.9)]))
    gaap.update(_flow("NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", [(s, e, 0.2) for s, e in QUARTERS]))
    gaap.update(_flow("PaymentsToAcquirePropertyPlantAndEquipment", [(s, e, 0.05) for s, e in QUARTERS]))
    f = extract("ITT", 216228, {"facts": {"us-gaap": gaap}}, today=TODAY)
    assert f.fcf_q is not None and round(f.fcf_q / B, 2) == 0.15


CFG = load_config()


def _g5(**kw):
    x = ScreenInputs(ticker="T", fundamentals_source="SEC XBRL", quarter_end="2026-09-30", **kw)
    return next(c for c in gates(x, CFG) if c.code == "G5")


def test_g5_adds_interest_back_on_pretax_basis():
    # ETN: 19.288B net debt / (4.916 pre-tax + 1.39 D&A + 0.575 interest) = 2.80x (not 3.06x).
    c = _g5(
        debt=20.106 * B,
        cash_and_st_investments=0.818 * B,
        operating_income_ttm=4.916 * B,
        da_ttm=1.39 * B,
        operating_income_is_pretax=True,
        interest_ttm=0.575 * B,
    )
    assert "2.80x" in c.value and "pre-tax income + interest" in c.value and c.result == FAIL


def test_g5_lease_label_follows_debt_basis():
    c = _g5(debt=1 * B, cash_and_st_investments=2 * B, operating_income_ttm=1 * B, debt_includes_finance_leases=True)
    assert c.result == PASS and "incl. finance leases" in c.value


def test_g2_labels_pretax_income():
    x = ScreenInputs(
        ticker="T", fundamentals_source="SEC XBRL", quarter_end="2026-09-30",
        operating_income_q=1.8 * B, operating_income_is_pretax=True, fcf_q=1.0 * B,
    )
    c = next(c for c in gates(x, CFG) if c.code == "G2")
    assert c.value.startswith("pre-tax income (no operating-income line)")


# --- CR-2: no gates on a stale SEC quarter -----------------------------------------------------

from datetime import date  # noqa: E402


def _inst_form(tag, end, val, form="10-Q"):
    return {tag: {"units": {"USD": [{"end": end, "val": val * B, "filed": "2026-11-05", "form": form}]}}}


def test_revenue_tag_stopping_after_q1_marks_sec_gates_unverified():
    # DUK-like: revenue tag last reported for Q1, but the newest 10-Q covers Q3.
    gaap = {}
    gaap.update(_flow("Revenues", [("2025-01-01", "2025-03-31", 7.0), ("2026-01-01", "2026-03-31", 8.0)]))
    gaap.update(_inst_form("Assets", "2026-09-30", 190.0))
    f = extract("DUK", 1326160, {"facts": {"us-gaap": gaap}}, today=date(2026, 12, 30))
    assert f.source.startswith("UNVERIFIED") and "2026-03-31" in f.source and "2026-09-30" in f.source
    assert f.revenue_q is None
    x = ScreenInputs(ticker="DUK", fundamentals_source=f.source, quarter_end=f.quarter_end)
    by = {c.code: c.result for c in gates(x, CFG)}
    assert by["G1"] == by["G2"] == "UNKNOWN"


def test_quarter_older_than_200_days_is_unverified_even_without_newer_filing():
    gaap = _flow("Revenues", [("2025-01-01", "2025-03-31", 7.0), ("2026-01-01", "2026-03-31", 8.0)])
    f = extract("OLD", 1, {"facts": {"us-gaap": gaap}}, today=date(2026, 12, 30))
    assert "more than 200 days old" in f.source


def test_current_quarter_is_not_flagged():
    gaap = _flow("Revenues", [(s, e, 7.0) for s, e in QUARTERS] + [("2025-07-01", "2025-09-30", 6.0)])
    gaap.update(_inst_form("Assets", "2026-09-30", 10.0))
    f = extract("NEW", 1, {"facts": {"us-gaap": gaap}}, today=date(2026, 12, 30))
    assert f.source == "SEC XBRL" and f.revenue_q == 7.0 * B
