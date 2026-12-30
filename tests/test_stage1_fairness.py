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


# --- audit CR-1 / U1 / F7: deterministic admission, shard growth, recorded outcomes -----------

import json  # noqa: E402
from datetime import date  # noqa: E402

CFG2 = {"data": {"min_market_cap": 1e10}, "universe": {"prefilter_min_revenue_growth": 0.15, "max_stage2": 2}}


def _shard(dir_, t, periods, revenue):
    (dir_ / f"{t}.json").write_text(
        json.dumps({"financials": {"quarterly": {"periods": periods, "lines": {"revenue": revenue}}}})
    )


def _no_frames(monkeypatch):
    monkeypatch.setattr(sec_facts, "frames_revenue_growth", lambda: ({}, "CY2026Q3"))
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {})


def test_shard_growth_admits_non_calendar_fiscal_year_grower(monkeypatch, tmp_path):
    # AVGO: 35,442M (2026-11-01) vs 18,015M (2025-11-02) = +96.7%; missing from CY frames.
    _no_frames(monkeypatch)
    _shard(tmp_path, "AVGO", ["2025-11-02", "2026-02-01", "2026-05-03", "2026-08-02", "2026-11-01"],
           [18015e6, 19311e6, 22187e6, 29591e6, 35442e6])
    keep, stats = policy_screen.stage1_from_all_stocks(
        [], CFG2, ["AVGO", "ZZZ", "YYY"], today=date(2026, 12, 30), shard_dir=tmp_path
    )
    assert keep[0] == "AVGO" and stats["growth_from_shards"] == 1
    assert stats["droppedByCap"] == ["ZZZ"] and stats["droppedByCapUnknownGrowth"] == ["ZZZ"]


def test_stale_or_mismatched_shard_quarters_are_not_used(monkeypatch, tmp_path):
    _no_frames(monkeypatch)
    _shard(tmp_path, "PBR", ["2010-09-30", "2011-09-30"], [1e9, 2e9])  # latest quarter years old
    _shard(tmp_path, "ODD", ["2026-03-31", "2026-09-30"], [1e9, 2e9])  # no year-ago quarter
    assert policy_screen._shard_growth("PBR", date(2026, 12, 30), tmp_path)[0] is None
    assert policy_screen._shard_growth("ODD", date(2026, 12, 30), tmp_path)[0] is None


def test_shard_growth_below_bar_is_recorded(monkeypatch, tmp_path):
    _no_frames(monkeypatch)
    _shard(tmp_path, "SLOW", ["2025-09-30", "2026-09-30"], [100e6, 105e6])
    keep, stats = policy_screen.stage1_from_all_stocks([], CFG2, ["SLOW"], today=date(2026, 12, 30), shard_dir=tmp_path)
    assert keep == [] and stats["belowGrowth"] == ["SLOW"]


def test_unknown_growth_priority_is_index_then_revenue_not_input_order(monkeypatch, tmp_path):
    _no_frames(monkeypatch)
    for t, rev in (("SMALL", 1e9), ("LARGE", 9e9)):
        _shard(tmp_path, t, ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"], [rev] * 4)
    stocks = [{"ticker": "NOIDX"}, {"ticker": "SMALL", "indices": ["S&P 500"]}, {"ticker": "LARGE", "indices": ["S&P 500"]}]
    for order in (stocks, stocks[::-1]):
        keep, stats = policy_screen.stage1_from_all_stocks(order, CFG2, today=date(2026, 12, 30), shard_dir=tmp_path)
        assert set(keep) == {"LARGE", "SMALL"} and stats["droppedByCap"] == ["NOIDX"]


def test_secondary_share_classes_are_not_screened(monkeypatch, tmp_path):
    _no_frames(monkeypatch)
    meta = {"GOOGL": {"primary": True}, "GOOG": {"primary": False}}
    keep, stats = policy_screen.stage1_from_all_stocks(
        [], CFG2, ["GOOGL", "GOOG"], universe_meta=meta, today=date(2026, 12, 30), shard_dir=tmp_path
    )
    assert keep == ["GOOGL"] and stats["secondaryClassesSkipped"] == ["GOOG"]
