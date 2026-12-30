"""Tests for domain.policy_screen and adapters.sec_facts extraction. Synthetic fixtures only."""

from datetime import date, datetime, timedelta

from adapters.sec_facts import _debt_at, extract, first_quarterly, quarterly, ttm
from domain.policy_screen import (
    FAIL,
    NA,
    PASS,
    UNKNOWN,
    ScreenInputs,
    load_config,
    max_drawdown,
    screen,
)

CFG = load_config()


def prices(n_years=11, dip=0.0, end=datetime(2026, 12, 18)):
    days = int(365.25 * n_years)
    out = []
    for i in range(days):
        d = end - timedelta(days=days - 1 - i)
        v = 100.0 * (1 + dip) if days // 2 <= i < days // 2 + 30 else 100.0 + i * 0.01
        out.append((d, v))
    return out


def good(**kw):
    base = dict(
        ticker="GOOD",
        sector="Technology",
        market_cap=50e9,
        price=100.0,
        prices=prices(),
        fundamentals_source="SEC XBRL",
        quarter_end="2026-09-30",
        revenue_q=1200.0,
        revenue_q_prior_year=1000.0,
        operating_income_q=200.0,
        operating_income_ttm=800.0,
        revenue_ttm=4500.0,
        fcf_q=180.0,
        fcf_ttm=700.0,
        sbc_ttm=100.0,
        da_ttm=100.0,
        cash_and_st_investments=900.0,
        debt=500.0,
        eps_current_fy=4.0,
        eps_growth_current_fy=0.20,
        eps_next_fy=4.8,
        eps_growth_next_fy=0.20,
        eps_surprises=[0.05] * 8,
    )
    base.update(kw)
    return ScreenInputs(**base)


def by(res):
    return {c.code: c.result for c in res.checks}


def test_clean_pass():
    r = screen(good(), CFG)
    assert r.verdict == PASS, r.reason
    assert all(v == PASS for v in by(r).values())


def test_d1_small_company_fails():
    r = screen(good(market_cap=5e9), CFG)
    assert by(r)["D1"] == FAIL and r.verdict == FAIL


def test_d2_short_history_fails():
    r = screen(good(prices=prices(n_years=6)), CFG)
    assert by(r)["D2"] == FAIL and r.verdict == FAIL


def test_d3_deep_drawdown_fails():
    p = prices(dip=-0.7)
    assert max_drawdown(p) < -0.6
    assert by(screen(good(prices=p), CFG))["D3"] == FAIL


def test_d3_uses_worse_source_when_they_disagree():
    r = screen(good(prices=prices(dip=-0.5), prices_check=prices(dip=-0.65)), CFG)
    assert by(r)["D3"] == FAIL and any("disagree" in n for n in r.notes)


def test_g1_slow_growth_fails_required():
    r = screen(good(revenue_q=1100.0), CFG)  # +10%
    assert by(r)["G1"] == FAIL and r.verdict == FAIL


def test_g2_negative_fcf_fails():
    assert by(screen(good(fcf_q=-1.0), CFG))["G2"] == FAIL


def test_g3_high_sbc_rescued_by_fcf_cover():
    r = screen(
        good(sbc_ttm=600.0, fcf_ttm=700.0), CFG
    )  # 13% of revenue but FCF covers it
    assert by(r)["G3"] == PASS


def test_g4_peg_uses_current_fy_and_fails_when_high():
    r = screen(good(price=200.0), CFG)  # P/E 50 / 20 = 2.5
    assert by(r)["G4"] == FAIL and r.verdict == FAIL


def test_g4_negative_growth_fails():
    assert by(screen(good(eps_growth_current_fy=-0.05), CFG))["G4"] == FAIL


def test_g5_net_debt_over_cap_fails():
    r = screen(good(debt=3500.0), CFG)  # net debt 2600 / EBITDA 900 = 2.9x
    assert by(r)["G5"] == FAIL


def test_g6_counts_misses():
    assert (
        by(
            screen(good(eps_surprises=[0.1, -0.1, 0.1, -0.1, 0.1, -0.1, 0.1, 0.1]), CFG)
        )["G6"]
        == FAIL
    )
    assert by(screen(good(eps_surprises=[0.1] * 4), CFG))["G6"] == UNKNOWN


def test_two_optional_fails_is_fail():
    r = screen(good(debt=3500.0, eps_surprises=[-0.1] * 8), CFG)
    assert r.verdict == FAIL and "G3" in r.reason


def test_unknown_required_gives_incomplete_not_pass():
    r = screen(
        good(fundamentals_source="UNVERIFIED: foreign filer", revenue_q=None), CFG
    )
    assert r.verdict == "INCOMPLETE"


def test_financials_mark_na_not_fail():
    r = screen(good(sector="Financial Services", industry="Banks - Diversified", fcf_q=None, fcf_ttm=None), CFG)
    b = by(r)
    assert b["G3"] == NA and b["G5"] == NA and b["G2"] == PASS
    assert (
        r.verdict == "INCOMPLETE"
    )  # only G6 can count -> can't reach 2 of 3; needs judgment


# --- SEC extraction ---------------------------------------------------------


def _fact(start, end, val, filed="2026-10-30"):
    return {"start": start, "end": end, "val": val, "filed": filed, "form": "10-Q"}


def test_quarterly_from_ytd_differencing():
    g = {
        "NetCashProvidedByUsedInOperatingActivities": {
            "units": {
                "USD": [
                    _fact("2026-01-01", "2026-03-31", 100),
                    _fact("2026-01-01", "2026-06-30", 250),
                    _fact("2026-01-01", "2026-09-30", 420),
                ]
            }
        }
    }
    q = quarterly(g, ["NetCashProvidedByUsedInOperatingActivities"])
    assert q == {"2026-03-31": 100, "2026-06-30": 150, "2026-09-30": 170}


def test_latest_filed_wins_across_tags():
    g = {
        "Revenues": {
            "units": {"USD": [_fact("2026-07-01", "2026-09-30", 90, "2026-10-01")]}
        },
        "RevenueFromContractWithCustomerExcludingAssessedTax": {
            "units": {"USD": [_fact("2026-07-01", "2026-09-30", 100, "2026-11-01")]}
        },
    }
    assert quarterly(
        g, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"]
    ) == {"2026-09-30": 100}


def test_stale_capex_tag_does_not_shadow_current_one():
    g = {
        "PaymentsToAcquirePropertyPlantAndEquipment": {
            "units": {"USD": [_fact("2022-01-01", "2022-03-31", 5)]}
        },
        "PaymentsToAcquireProductiveAssets": {
            "units": {"USD": [_fact("2026-07-01", "2026-09-30", 9)]}
        },
    }
    q, tag = first_quarterly(
        g,
        [
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "PaymentsToAcquireProductiveAssets",
        ],
    )
    assert tag == "PaymentsToAcquireProductiveAssets" and q == {"2026-09-30": 9}


def test_ttm_requires_four_consecutive_quarters():
    assert ttm({"2026-03-31": 1, "2026-06-30": 1, "2026-09-30": 1}) is None
    assert ttm(
        {"2025-12-31": 1, "2026-03-31": 2, "2026-06-30": 3, "2026-09-30": 4}
    ) == (10, "2026-09-30")
    assert (
        ttm({"2024-12-31": 1, "2026-03-31": 2, "2026-06-30": 3, "2026-09-30": 4})
        is None
    )


def _inst(end, val, filed="2026-10-30"):
    return {"end": end, "val": val, "filed": filed}


def test_debt_uses_debtcurrent_without_double_counting():
    g = {
        "LongTermDebtNoncurrent": {"units": {"USD": [_inst("2026-09-30", 21897)]}},
        "DebtCurrent": {"units": {"USD": [_inst("2026-09-30", 17028)]}},
        "LongTermDebtCurrent": {"units": {"USD": [_inst("2026-09-30", 6457)]}},
    }
    assert _debt_at(g, "2026-09-30", []) == 38925  # PG, matches verified figure


def test_debt_assumed_zero_only_after_a_year_of_silence():
    g = {"LongTermDebt": {"units": {"USD": [_inst("2023-07-31", 1991)]}}}
    notes = []
    assert _debt_at(g, "2026-10-31", notes) == 0.0 and "assumed 0" in notes[0]
    g2 = {"LongTermDebt": {"units": {"USD": [_inst("2026-06-30", 1991)]}}}
    assert _debt_at(g2, "2026-09-30", []) is None


def test_foreign_filer_marked_unverified():
    f = extract("ASML", 937966, {"facts": {"ifrs-full": {}}})
    assert f.source.startswith("UNVERIFIED")


def test_g2_quarter_fcf_fails_even_if_ttm_positive():
    # GOOGL Q3 2026: quarter FCF -9.1B, TTM +19.7B -> fails on the quarterly basis
    r = screen(good(fcf_q=-9065.0, fcf_ttm=19747.0), CFG)
    assert by(r)["G2"] == FAIL


def test_asset_manager_is_scored_not_na():
    r = screen(good(sector="Financial Services", industry="Asset Management"), CFG)
    assert by(r)["G3"] == PASS and by(r)["G5"] == PASS


def test_g4_switches_to_next_fy_near_year_end():
    # current FY PEG 25/12.5... use numbers where the bases disagree
    x = good(price=100.0, eps_current_fy=4.0, eps_growth_current_fy=0.10,
             eps_next_fy=5.0, eps_growth_next_fy=0.25)
    x.fy_ends_in_days = 300
    assert by(screen(x, CFG))["G4"] == FAIL  # current FY: 25 / 10 = 2.5
    x.fy_ends_in_days = 10
    assert by(screen(x, CFG))["G4"] == PASS  # next FY: 20 / 25 = 0.8


def test_g4_flags_base_effect_growth():
    r = screen(good(eps_growth_current_fy=0.8), CFG)
    g4 = next(c for c in r.checks if c.code == "G4")
    assert "base effect" in g4.value


def test_revenue_growth_uses_one_tag_when_possible():
    g = {
        "Revenues": {"units": {"USD": [
            _fact("2025-07-01", "2025-09-30", 50, "2025-11-01"),
            _fact("2026-07-01", "2026-09-30", 55, "2026-11-01"),
        ]}},
        # A narrower tag filed later for the current quarter only must not be mixed in
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
            _fact("2026-07-01", "2026-09-30", 40, "2026-12-01"),
        ]}},
    }
    f = extract("X", 1, {"facts": {"us-gaap": g}}, today=date(2026, 12, 30))
    assert (f.revenue_q, f.revenue_q_prior_year) == (55, 50)


def test_log_redaction_hides_keys():
    from adapters.base import _redact_url

    u = "https://finnhub.io/api/v1/x?symbol=MSFT&token=SECRET123&from=1"
    assert "SECRET123" not in _redact_url(u) and "token=***" in _redact_url(u)
    assert "abc" not in _redact_url("https://api.stlouisfed.org/fred?api_key=abc&file_type=json")


def test_rank_and_context_never_change_verdicts(monkeypatch):
    import orchestration.policy_screen as ops

    rows = [
        {"ticker": "A", "verdict": "PASS", "reason": "r1", "checks": [], "notes": [], "marketCap": 2},
        {"ticker": "B", "verdict": "INCOMPLETE", "reason": "r2", "checks": [], "notes": [], "marketCap": 1},
        {"ticker": "C", "verdict": "FAIL", "reason": "r3", "checks": [], "notes": [], "marketCap": 3},
    ]
    monkeypatch.setattr(ops, "screen_ticker", lambda t, cfg, cross_check: dict(next(r for r in rows if r["ticker"] == t)))

    def boom(*a, **k):
        raise RuntimeError("network down")

    for name in ("attach_ranks", "attach_context", "build_context"):
        if hasattr(ops, name):
            monkeypatch.setattr(ops, name, boom, raising=False)
    monkeypatch.setattr(ops.tiingo, "available", lambda: False)
    out = ops.run_screen(["A", "B", "C"])  # must not raise
    got = {r["ticker"]: (r["verdict"], r["reason"]) for r in out["rows"]}
    assert got == {"A": ("PASS", "r1"), "B": ("INCOMPLETE", "r2"), "C": ("FAIL", "r3")}


def test_history_start_override_drops_stitched_history():
    """DELL-style case: vendor history stitches an older security; config cuts it off."""
    cfg = {**CFG, "history_start": {"GOOD": "2018-12-28"}}
    r = screen(good(prices=prices(n_years=10.4)), cfg)
    d2 = next(c for c in r.checks if c.code == "D2")
    assert d2.result == FAIL and d2.value.startswith("8.0")
    assert r.verdict == FAIL
    assert any("[history_start]" in n for n in r.notes)


def test_history_start_override_handles_tz_aware_and_other_tickers():
    from datetime import timezone

    tz = [(d.replace(tzinfo=timezone.utc), v) for d, v in prices(n_years=10.4)]
    cfg = {**CFG, "history_start": {"GOOD": "2018-12-28"}}
    d2 = next(c for c in screen(good(prices=tz), cfg).checks if c.code == "D2")
    assert d2.result == FAIL
    other = screen(good(ticker="OTHER", prices=prices(n_years=10.4)), cfg)
    assert next(c for c in other.checks if c.code == "D2").result == PASS


def test_dell_history_start_configured():
    assert CFG["history_start"]["DELL"] == "2018-12-28"


def test_broker_with_bank_cash_flows_is_flagged_not_reclassified():
    # U4: SCHW (Yahoo industry 'Capital Markets') ranked #1 on brokerage cash flows. The verdict
    # logic is unchanged (rule decision is the owner's); the row carries a visible flag.
    from domain.policy_screen import FIN_FLAG_NOTE

    r = screen(good(industry="Capital Markets"), CFG)
    assert r.notes[0] == FIN_FLAG_NOTE
    assert screen(good(industry="Capital Markets"), CFG).verdict == screen(good(), CFG).verdict
    assert FIN_FLAG_NOTE not in screen(good(industry="Software - Infrastructure"), CFG).notes
