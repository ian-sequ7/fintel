"""ACQUIRED / CYCLICAL-PEAK flags: fixtures only, and proof they never move a verdict or rank."""

import ast
import copy
from pathlib import Path

from adapters import sec_facts
from domain.growth_flags import growth_flags
from domain.policy_screen import load_config
from orchestration import policy_screen as ops
from orchestration.growth_flags import attach_growth_flags
from orchestration.public_report import public_policy_screen

ROOT = Path(__file__).resolve().parent.parent
CFG = load_config()["context_flags"]


def inputs(**kw):
    base = dict(
        quarter_end="2026-09-30", prior_end="2025-09-30", revenue_q=110.0, revenue_q_prior_year=100.0,
        revenue_ttm_prior=1000.0, goodwill=100.0, goodwill_prior=100.0, assets=1000.0, assets_prior=1000.0,
        acquisitions_ttm=0.0, acquisitions_floor=0.0, opm_ttm=0.20, opm_prior_max=0.20,
        opm_prior_max_year="2024-12", opm_prior_years=8,
    )  # fmt: skip
    return sec_facts.GrowthInputs("SEC XBRL", **(base | kw))


def legs(flag):
    return [leg["leg"] for leg in flag.get("legs", [])]


def test_clear_when_nothing_moved():
    f = growth_flags(inputs(), "Semiconductors", CFG)
    assert f["acquired"] == f["cyclicalPeak"] == {"status": "CLEAR"}


def test_each_acquired_leg():
    for kw, leg in (
        ({"goodwill": 126.0}, "goodwill"),
        ({"goodwill_prior": 0.0}, "goodwill"),
        ({"assets": 1300.0, "revenue_q": 116.0}, "assets"),
        ({"acquisitions_ttm": 101.0}, "acquisitions"),
        ({"acquisitions_ttm": None, "acquisitions_floor": 101.0}, "acquisitions"),
    ):
        flag = growth_flags(inputs(**kw), None, CFG)["acquired"]
        assert (flag["status"], legs(flag)) == ("FLAG", [leg]), kw
    assert growth_flags(inputs(assets=1300.0), None, CFG)["acquired"]["status"] == "CLEAR"  # revenue +10% only


def test_cyclical_legs_and_industry_list():
    assert legs(growth_flags(inputs(opm_ttm=0.26), None, CFG)["cyclicalPeak"]) == ["margin"]
    surge = inputs(revenue_q=150.0)
    assert legs(growth_flags(surge, "Semiconductor Equipment & Materials", CFG)["cyclicalPeak"]) == ["revenue surge"]
    assert growth_flags(surge, "Software - Application", CFG)["cyclicalPeak"]["status"] == "CLEAR"


def test_missing_data_is_unknown_never_clear():
    assert growth_flags(inputs(goodwill=None), None, CFG)["acquired"]["status"] == "UNKNOWN"
    assert growth_flags(inputs(acquisitions_ttm=None), None, CFG)["acquired"]["status"] == "UNKNOWN"
    assert growth_flags(inputs(opm_prior_years=4), None, CFG)["cyclicalPeak"]["status"] == "UNKNOWN"
    assert growth_flags(inputs(revenue_q=200.0), None, CFG)["cyclicalPeak"]["status"] == "UNKNOWN"  # no industry
    empty = growth_flags(sec_facts.GrowthInputs("UNVERIFIED: x"), "Steel", CFG)
    assert empty["acquired"]["status"] == empty["cyclicalPeak"]["status"] == "UNKNOWN"


def test_trailing_cash_flow_from_year_to_date_facts():
    def fact(start, end, val):
        return {"start": start, "end": end, "val": val, "filed": end}

    gaap = {sec_facts.ACQUISITION_TAG: {"units": {"USD": [
        fact("2025-01-01", "2025-09-30", 30), fact("2025-01-01", "2025-12-31", 50),
        fact("2026-01-01", "2026-09-30", 80),
    ]}}}  # fmt: skip
    total, floor = sec_facts._trailing_cash_flow(gaap, sec_facts.ACQUISITION_TAG, "2026-09-30")
    assert total == 80 + 50 - 30
    assert floor == 80
    assert sec_facts._trailing_cash_flow({}, sec_facts.ACQUISITION_TAG, "2026-09-30") == (None, None)


def test_attach_survives_sec_outage():
    calls = []

    def down(ticker):
        calls.append(ticker)
        raise sec_facts.SecError("down")

    rows = [{"ticker": str(i), "verdict": "PASS"} for i in range(10)]
    attach_growth_flags(rows, {r["ticker"]: None for r in rows}, load_config(), fetch=down)
    assert len(calls) == 4
    assert all(r["growthFlags"]["acquired"]["status"] == "UNKNOWN" for r in rows)


def test_verdict_reason_and_rank_identical_with_flags_on_or_off(monkeypatch):
    def fake_screen(ticker, cfg, cross_check, known=None):
        row = {"ticker": ticker, "verdict": "PASS" if ticker != "C" else "FAIL", "reason": f"r-{ticker}",
               "checks": [], "errors": [], "marketCap": 1.0}  # fmt: skip
        row["_inputs"] = (ops.ScreenInputs(ticker=ticker, as_of="2026-12-30", industry="Steel"), [])
        return row

    def ranks(rows):
        for i, r in enumerate(rows):
            r["rank"] = i + 1

    monkeypatch.setattr(ops, "screen_ticker", fake_screen)
    monkeypatch.setattr(ops, "attach_ranks", ranks)
    monkeypatch.setattr(ops, "attach_context", lambda rows: None)
    monkeypatch.setattr(ops.tiingo, "available", lambda: False)

    def run(attach):
        monkeypatch.setattr(ops, "attach_growth_flags", attach)
        return ops.run_screen(["A", "B", "C"])["rows"]

    def fire(rows, industries, cfg):
        attach_growth_flags(rows, industries, cfg, fetch=lambda t: inputs(goodwill=500.0, opm_ttm=0.9))

    on, off = run(fire), run(lambda *a: None)
    assert all(r["growthFlags"]["acquired"]["status"] == "FLAG" for r in on)
    assert [{k: v for k, v in r.items() if k != "growthFlags"} for r in on] == off


def test_scoring_modules_never_read_growth_flags():
    for rel in ("domain/policy_screen.py", "domain/longterm_rank.py", "orchestration/longterm_rank.py",
                "domain/personal_checks.py"):  # fmt: skip
        text = (ROOT / rel).read_text()
        assert "growthFlags" not in text and "growth_flags" not in text, rel
        ast.parse(text)


def test_public_report_keeps_only_flag_names_and_sec_values():
    flags = growth_flags(inputs(goodwill=200.0, revenue_q=150.0), "Semiconductors", CFG)
    dirty = copy.deepcopy(flags) | {"industry": "Semiconductors"}
    dirty["acquired"]["legs"][0]["price"] = 1.0
    out = public_policy_screen({"rows": [{"ticker": "A", "verdict": "PASS", "growthFlags": dirty}]})
    assert out["rows"][0]["growthFlags"] == flags
    assert "Semiconductor" not in str(out)
