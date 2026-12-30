"""Universe builder (screen mocked), policy stage 1 with the universe, ifrs-full statements."""

from __future__ import annotations

import datetime as dt
import json

from adapters import sec_facts
from orchestration import policy_screen, universe_builder as ub


def _q(sym, name, cap=2e10, adv=1e6, ex="NYQ", ccy="USD", qt="EQUITY"):
    return {
        "symbol": sym, "longName": name, "exchange": ex, "quoteType": qt,
        "marketCap": cap, "averageDailyVolume3Month": adv, "financialCurrency": ccy,
    }


ROWS = [
    _q("GOOGL", "Alphabet Inc.", adv=2e7, ex="NMS"),
    _q("GOOG", "Alphabet Inc.", adv=1e7, ex="NMS"),
    _q("TSM", "Taiwan Semiconductor", ccy="TWD"),
    _q("SPY", "SPDR S&P 500 ETF Trust", qt="ETF"),
    _q("PHYS", "Sprott Physical Gold Trust"),
    _q("JPM-PC", "JPMorgan Chase & Co.", cap=None),
    _q("ABC-WT", "ABC Warrants"),
    _q("XYZ", "Foo Acquisition Corp"),
    _q("PLD", "Prologis Realty Trust, Inc."),
    _q("TSM", "Taiwan Semiconductor", ccy="TWD"),  # duplicate row
]
INDEX = [
    {"ticker": "SMALL", "name": "Small Cap Co (page does not exist)", "indices": ["S&P 500"]},
    {"ticker": "PLD", "name": "Prologis", "indices": ["S&P 500"]},
]
CIKS = {"GOOGL": 1652044, "GOOG": 1652044, "TSM": 1046179}


def test_build_universe_filters_unions_groups_and_has_no_caps():
    sec_ex = {"GOOGL": {"name": "Alphabet Inc.", "exchange": "Nasdaq"}, "TSM": {"name": "TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", "exchange": "NYSE"}}
    u = ub.build_universe(
        ROWS, INDEX, CIKS, now=dt.datetime(2026, 12, 26, tzinfo=dt.timezone.utc),
        sec_exchange=sec_ex, foreign={"TSM": True, "PLD": False},
    )
    by = {t["ticker"]: t for t in u["tickers"]}
    assert set(by) == {"GOOGL", "GOOG", "TSM", "PLD", "SMALL"}  # ETF/trust/pref/warrant/SPAC out, TSM once
    assert u["count"] == 5 and u["rule"] == ub.RULE
    assert by["SMALL"]["indices"] == ["S&P 500"] and by["SMALL"]["name"] == "Small Cap Co"
    assert by["PLD"]["indices"] == ["S&P 500"]  # REIT kept, index merged
    assert by["TSM"]["foreign"] is True and by["PLD"]["foreign"] is False and by["GOOG"]["foreign"] is None
    # SEC-4: name/exchange from SEC company_tickers_exchange, never Yahoo codes like NMS/NYQ
    assert by["TSM"]["exchange"] == "NYSE" and by["GOOGL"]["exchange"] == "Nasdaq"
    assert by["TSM"]["name"].startswith("TAIWAN") and by["PLD"]["name"] == "Prologis"
    assert not any(t["exchange"] in ub.EXCHANGES for t in u["tickers"])
    assert by["GOOGL"]["primary"] and not by["GOOG"]["primary"]  # most liquid class
    assert by["GOOGL"]["cik"] == by["GOOG"]["cik"] == 1652044 and by["SMALL"]["cik"] is None
    blob = json.dumps(u).lower()
    assert "marketcap" not in blob and "price" not in blob and "volume" not in blob


def test_foreign_flag_from_sec_shard_form(tmp_path):
    (tmp_path / "TSM.json").write_text(json.dumps({"sourceFiling": {"form": "20-F"}}))
    (tmp_path / "PLD.json").write_text(json.dumps({"sourceFiling": {"form": "10-Q"}}))
    assert ub.foreign_from_shards(["TSM", "PLD", "NONE"], tmp_path) == {"TSM": True, "PLD": False}


def test_sec_exchange_rows_parses_fields_data():
    raw = {"fields": ["cik", "name", "ticker", "exchange"], "data": [[1, "Agilent", "A", "NYSE"], [2, "Brk", "BRK.B", "NYSE"]]}
    assert ub.sec_exchange_rows(raw) == {"A": {"name": "Agilent", "exchange": "NYSE"}, "BRK-B": {"name": "Brk", "exchange": "NYSE"}}


def test_share_classes_group_by_name_when_cik_unknown():
    u = ub.build_universe(ROWS[:2], [], {}, sec_exchange={"GOOGL": {"name": "Alphabet Inc."}, "GOOG": {"name": "Alphabet Inc."}})
    assert sorted(t["primary"] for t in u["tickers"]) == [False, True]


def test_screen_paginates():
    pages = [
        {"quotes": [{"symbol": str(i)} for i in range(250)], "total": 400},
        {"quotes": [{"symbol": str(i)} for i in range(150)], "total": 400},
    ]
    offsets = []

    def fake(q, size, offset, **k):
        offsets.append((size, offset))
        return pages[len(offsets) - 1]

    assert len(ub.screen_us_large_caps(fake)) == 400
    assert offsets == [(250, 0), (250, 250)]


def test_fallback_screen_uses_caps_and_sec_exchanges():
    rows = [
        {"ticker": "AAA", "name": "A", "exchange": "Nasdaq"},
        {"ticker": "BBB", "name": "B", "exchange": "OTC"},
        {"ticker": "CCC", "name": "C", "exchange": "NYSE"},
    ]
    out = ub.fallback_screen(rows, cap_fn=lambda t: {"AAA": 5e10, "CCC": 1e9}.get(t))
    assert [r["symbol"] for r in out] == ["AAA"]


def test_freshness_and_ensure_reuses_recent_file(tmp_path, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    fresh = {"generatedAt": now.isoformat(), "tickers": [{"ticker": "A"}]}
    stale = {"generatedAt": (now - dt.timedelta(days=8)).isoformat(), "tickers": [{"ticker": "A"}]}
    assert ub.is_fresh(fresh) and not ub.is_fresh(stale) and not ub.is_fresh(None)
    p = tmp_path / "u.json"
    p.write_text(json.dumps(fresh))
    monkeypatch.setattr(ub, "build", lambda *a: (_ for _ in ()).throw(AssertionError("rebuilt")))
    assert ub.ensure_universe(path=p) == fresh
    p.write_text(json.dumps(stale))
    assert ub.ensure_universe(path=p) == stale  # rebuild fails -> stale file kept, no raise


# --------------------------------------------------------------------------- stage 1


def test_stage1_includes_universe_names_and_ranks_them_after(monkeypatch, tmp_path):
    monkeypatch.setattr(sec_facts, "frames_revenue_growth", lambda: ({77: 0.30}, "CY2026Q3"))
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {"NEW": 77, "SLOW": 78})
    cfg = {"data": {"min_market_cap": 1e10}, "universe": {"prefilter_min_revenue_growth": 0.15, "max_stage2": 10}}
    all_stocks = [{"ticker": "OLD", "marketCap": 5e10, "fundamentals": {"revenueGrowth": 0.2}}]
    keep, stats = policy_screen.stage1_from_all_stocks(all_stocks, cfg, ["OLD", "NEW", "SLOW", "NOCIK"], shard_dir=tmp_path)
    assert keep == ["OLD", "NEW", "NOCIK", "SLOW"]  # unknown-growth names kept, ranked last (ties by ticker)
    assert stats["universe_extra"] == 3 and stats["universe"] == 4


def test_stage1_without_universe_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(sec_facts, "frames_revenue_growth", lambda: ({}, "p"))
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {})
    cfg = {"data": {"min_market_cap": 1e10}, "universe": {"prefilter_min_revenue_growth": 0.15, "max_stage2": 10}}
    keep, stats = policy_screen.stage1_from_all_stocks([{"ticker": "A", "marketCap": 2e10}], cfg, shard_dir=tmp_path)
    assert keep == ["A"] and stats["universe_extra"] == 0


# --------------------------------------------------------------------------- ifrs-full
# Fixture built from documented ifrs-full tag names: mapping is UNVERIFIED against live data.


def _f(end, val, start=None, form="20-F"):
    r = {"end": end, "val": val, "form": form, "filed": "2026-03-01"}
    if start:
        r["start"] = start
    return r


def test_statements_ifrs_full_foreign_filer():
    facts = {"facts": {"ifrs-full": {
        "Revenue": {"units": {"TWD": [_f("2025-12-31", 3000, "2025-01-01"), _f("2024-12-31", 2500, "2024-01-01")]}},
        "ProfitLoss": {"units": {"TWD": [_f("2025-12-31", 900, "2025-01-01")]}},
        "DilutedEarningsLossPerShare": {"units": {"TWD/shares": [_f("2025-12-31", 12.3456, "2025-01-01")]}},
        "CashFlowsFromUsedInOperatingActivities": {"units": {"TWD": [_f("2025-12-31", 1500, "2025-01-01")]}},
        "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities": {"units": {"TWD": [_f("2025-12-31", 1000, "2025-01-01")]}},
        "Assets": {"units": {"TWD": [_f("2025-12-31", 8000)]}},
    }}}
    a = sec_facts.statements(facts)["annual"]
    assert a["currency"] == "TWD"
    assert a["periods"] == ["2024-12", "2025-12"]
    assert a["lines"]["revenue"] == [2500, 3000] and a["tags"]["revenue"] == "Revenue"
    assert a["lines"]["epsDiluted"][-1] == 12.3456
    assert a["lines"]["fcf"][-1] == 500
    assert a["lines"]["totalAssets"][-1] == 8000


def test_statements_us_gaap_unchanged_has_no_currency_key():
    gaap = {"Revenues": {"units": {"USD": [_f("2025-12-31", 10, "2025-01-01", "10-K")]}}}
    assert "currency" not in sec_facts.statements({"facts": {"us-gaap": gaap}})["annual"]
