"""Empty-financials regressions (Dec 2026): companyfacts-shaped fixtures, no network."""

from __future__ import annotations

from adapters import sec_facts
from orchestration import sec_shards


def _r(end, val, start=None, form="10-K", filed="2027-02-01"):
    r = {"end": end, "val": val, "form": form, "filed": filed, "accn": "x", "fy": 2026, "fp": "FY"}
    if start:
        r["start"] = start
    return r


def _gaap(**tags):
    return {"facts": {"us-gaap": {t: {"units": {u: rows}} for t, (u, rows) in tags.items()}}}


def test_52_53_week_years_are_accepted():
    # SYY-style 52/53-week fiscal years end on a Saturday near 30 June: 364 and 371 days.
    f = _gaap(
        Revenues=("USD", [
            _r("2025-06-28", 100, "2024-06-30"),  # 363 days
            _r("2026-07-04", 110, "2025-06-29"),  # 370 days
        ])
    )
    a = sec_facts.statements(f)["annual"]
    assert a["periods"] == ["2025-06", "2026-07"] and a["lines"]["revenue"] == [100, 110]


def test_amendment_only_used_when_no_original():
    f = _gaap(
        Revenues=("USD", [
            _r("2024-12-31", 90, "2024-01-01", "10-K/A", "2025-06-01"),
            _r("2024-12-31", 80, "2024-01-01", "10-K", "2025-02-01"),  # original wins though older
            _r("2025-12-31", 120, "2025-01-01", "10-K/A", "2026-06-01"),  # amendment only
        ])
    )
    a = sec_facts.statements(f)["annual"]
    assert a["lines"]["revenue"] == [80, 120]
    # order of rows must not matter
    f2 = _gaap(Revenues=("USD", list(reversed(f["facts"]["us-gaap"]["Revenues"]["units"]["USD"]))))
    assert sec_facts.statements(f2)["annual"]["lines"]["revenue"] == [80, 120]


def test_us_gaap_20f_and_40f_filers_are_not_restricted_to_10k():
    for form in ("20-F", "40-F", "10-KT"):
        f = _gaap(
            Revenues=("USD", [_r("2025-12-31", 500, "2025-01-01", form)]),
            Assets=("USD", [_r("2025-12-31", 900, None, form)]),
        )
        a = sec_facts.statements(f)["annual"]
        assert a["periods"] == ["2025-12"] and a["lines"]["totalAssets"] == [900], form


def test_missing_revenue_does_not_blank_other_lines():
    # Bank-style filer: no revenue tag at all, but net income and assets exist.
    f = _gaap(
        NetIncomeLoss=("USD", [_r("2025-12-31", 7, "2025-01-01")]),
        Assets=("USD", [_r("2025-12-31", 900)]),
    )
    a = sec_facts.statements(f)["annual"]
    assert a["periods"] == ["2025-12"]
    assert a["lines"]["revenue"] == [None] and a["lines"]["netIncome"] == [7]


def test_revenue_tag_fallbacks():
    for tag in ("SalesRevenueGoodsNet", "RegulatedAndUnregulatedOperatingRevenue"):
        f = _gaap(**{tag: ("USD", [_r("2025-12-31", 42, "2025-01-01")])})
        a = sec_facts.statements(f)["annual"]
        assert a["lines"]["revenue"] == [42] and a["tags"]["revenue"] == tag


def test_us_gaap_stub_falls_through_to_ifrs():
    f = {
        "facts": {
            "us-gaap": {"Assets": {"units": {"USD": [_r("2025-12-31", 1, None, "6-K")]}}},
            "ifrs-full": {
                "Revenue": {"units": {"EUR": [_r("2025-12-31", 300, "2025-01-01", "20-F")]}},
            },
        }
    }
    a = sec_facts.statements(f)["annual"]
    assert a["lines"]["revenue"] == [300] and a["currency"] == "EUR"


def test_ifrs_40f_amendment_form():
    f = {"facts": {"ifrs-full": {"Revenue": {"units": {"CAD": [_r("2025-10-31", 9, "2024-11-01", "40-F/A")]}}}}}
    assert sec_facts.statements(f)["annual"]["lines"]["revenue"] == [9]


def test_predecessor_cik_merge_gives_new_holdco_its_10k_history():
    new = {  # only 10-Qs under the new CIK, plus dei
        "facts": {
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [{"end": "2026-09-30", "val": 5}]}}},
            "us-gaap": {"Revenues": {"units": {"USD": [_r("2026-09-30", 30, "2026-07-01", "10-Q", "2026-11-02")]}}},
        }
    }
    old = _gaap(Revenues=("USD", [_r("2025-12-31", 400, "2025-01-01")]))
    assert sec_facts.statements(new)["annual"]["periods"] == []
    merged = sec_facts.merge_company_facts(new, old)
    st = sec_facts.statements(merged)
    assert st["annual"]["lines"]["revenue"] == [400]
    assert sec_shards.shares_outstanding(merged)["value"] == 5
    assert 2115436 in sec_facts.PREDECESSOR_CIKS and 2134688 in sec_facts.PREDECESSOR_CIKS


def test_regression_plain_10k_filer_output_unchanged():
    """Golden output for an already-good us-gaap 10-K filer (pre-fix behavior)."""
    f = _gaap(
        Revenues=("USD", [
            _r("2023-12-31", 1000, "2023-01-01", filed="2024-02-01"),
            _r("2024-12-31", 1200, "2024-01-01", filed="2025-02-01"),
            _r("2024-03-31", 250, "2024-01-01", "10-Q", "2024-05-01"),
            _r("2024-06-30", 290, "2024-04-01", "10-Q", "2024-08-01"),
            _r("2024-09-30", 310, "2024-07-01", "10-Q", "2024-11-01"),
        ]),
        NetIncomeLoss=("USD", [_r("2024-12-31", 100, "2024-01-01")]),
        Assets=("USD", [_r("2024-12-31", 5000)]),
    )
    st = sec_facts.statements(f)
    a, q = st["annual"], st["quarterly"]
    assert a["periods"] == ["2023-12", "2024-12"]
    assert a["lines"]["revenue"] == [1000, 1200]
    assert a["lines"]["netIncome"] == [None, 100] and a["lines"]["totalAssets"] == [None, 5000]
    assert a["tags"] == {"revenue": "Revenues", "netIncome": "NetIncomeLoss", "totalAssets": "Assets", "fcf": "ocf - capex"}
    assert q["lines"]["revenue"][-1] == 350 and q["periods"][-1] == "2024-12-31"
    assert "currency" not in a


def test_statements_version_is_5():
    assert sec_shards.STATEMENTS_VERSION == 5


def test_statements_carry_pretax_income_when_no_operating_income_line():
    # F10: LLY/KLAC have no OperatingIncomeLoss facts; G2 uses pre-tax income, so the table does too.
    def fy(y, v):
        return {"start": f"{y}-01-01", "end": f"{y}-12-31", "val": v, "filed": f"{y + 1}-02-01", "form": "10-K"}

    facts = {"facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [fy(2024, 1000), fy(2025, 1200)]}},
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
            "units": {"USD": [fy(2024, 200), fy(2025, 260)]}},
    }}}
    a = sec_facts.statements(facts)["annual"]
    assert a["lines"]["preTaxIncome"] == [200, 260] and a["lines"]["operatingIncome"] == [None, None]
