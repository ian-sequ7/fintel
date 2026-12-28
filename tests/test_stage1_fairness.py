"""Stage 1 admission under the max_stage2 cap must not starve universe-only names."""

from adapters import sec_facts
from orchestration import policy_screen


def test_cap_binding_admits_fast_universe_name_over_slow_index_names(monkeypatch):
    monkeypatch.setattr(sec_facts, "frames_revenue_growth", lambda: ({77: 0.60}, "CY2026Q3"))
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {"FAST": 77})
    cfg = {"data": {"min_market_cap": 1e10}, "universe": {"prefilter_min_revenue_growth": 0.15, "max_stage2": 2}}
    all_stocks = [
        {"ticker": "BIG", "marketCap": 9e11, "fundamentals": {"revenueGrowth": 0.16}},
        {"ticker": "MID", "marketCap": 5e11, "fundamentals": {"revenueGrowth": 0.18}},
    ]
    keep, stats = policy_screen.stage1_from_all_stocks(all_stocks, cfg, ["FAST"])
    assert set(keep) == {"FAST", "MID"}  # BIG (lowest growth) loses the last slot despite largest cap
    assert stats["stage2_dropped_by_cap"] == 1
