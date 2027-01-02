"""Stage 2 plumbing on a synthetic universe. No real Stage 2 data is read."""

import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from backtest import factors, rules, run, select, stage2
from domain.policy_screen import UNKNOWN
from tests.test_backtest_select import _facts
from universe_history import api

DAYS = pd.bdate_range("2000-01-03", "2027-03-31")
ALIVE = [f"N{i:02d}" for i in range(14)]
DIES = pd.Timestamp("2018-06-29")


def _rows(days, prices, split_on=None):
    rows = []
    for day, price in zip(days, prices):
        factor = 2.0 if split_on is not None and day == split_on else 1.0
        # as traded: twice the split-adjusted price before a 2:1 split
        raw = price * (2.0 if split_on is not None and day < split_on else 1.0)
        rows.append(
            {"date": f"{day.date()}T00:00:00.000Z", "close": raw, "adjClose": float(price), "splitFactor": factor}
        )
    return rows


@pytest.fixture
def universe(tmp_path, monkeypatch):
    """14 live names, one that collapses on PINK in 2018, one without a ticker, one without shares."""
    folder, facts_dir, out = tmp_path / "universe", tmp_path / "facts", tmp_path / "out"
    (folder / "prices").mkdir(parents=True)
    facts_dir.mkdir()
    rng = np.random.default_rng(11)
    entries, listings = [], ["ticker,exchange,assetType,priceCurrency,startDate,endDate"]
    floats = [{"end": f"{y}-06-30", "filed": f"{y + 1}-02-01", "val": 2e10} for y in range(2010, 2026)]
    for cik, ticker in enumerate([*ALIVE, "DEADQ", None, "NOSH"], 1):
        facts = _facts(float(1e9 * (1 + cik / 10)))
        if ticker == "NOSH":
            del facts["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]
        else:
            counts = [{"end": f"{y}-12-01", "filed": f"{y}-12-15", "val": 1e9} for y in range(2011, 2027)]
            facts["facts"]["dei"] = {"EntityCommonStockSharesOutstanding": {"units": {"shares": counts}}}
        (facts_dir / f"CIK{cik:010d}.json").write_text(json.dumps(facts))
        days = DAYS[DAYS <= DIES] if ticker == "DEADQ" else DAYS
        price = 100 * np.exp(rng.normal(0.0002, 0.005, len(days)).cumsum())
        if ticker == "DEADQ":
            price[-60:] = price[-61] * np.linspace(1, 0.2, 60)
        start, end = days[0].date().isoformat(), days[-1].date().isoformat()
        entries.append(
            {"cik": cik, "name": f"co {cik}", "ticker": ticker, "ticker_source": "sec_current",
             "match_confidence": 0.9, "first_price_date": start if ticker else None,
             "last_price_date": end if ticker else None, "delisted": ticker == "DEADQ", "facts": floats}
        )  # fmt: skip
        if ticker:
            split = days[2000] if ticker == "N00" else None
            path = api.price_path(folder, ticker, start)
            path.write_text(json.dumps({"status": "ok", "rows": _rows(days, price, split)}))
            exchange = "PINK" if ticker == "DEADQ" else "NYSE"
            listings.append(f"{ticker},{exchange},Stock,USD,{start},{end}")
    (folder / "universe.json").write_text(json.dumps({"threshold": 5e9, "entries": entries}))
    (folder / "company_tickers.json").write_text("{}")
    (folder / "cover_hints.json").write_text(json.dumps({"15": {"cover_symbols": ["DEAD"]}}))
    with zipfile.ZipFile(folder / "supported_tickers.zip", "w") as z:
        z.writestr("supported_tickers.csv", "\n".join(listings))
    vendor = stage2.vendor_dir(out)
    vendor.mkdir(parents=True)
    vti = pd.DataFrame({"VTI": 100 * 1.0002 ** np.arange(len(DAYS))}, index=DAYS)
    for name, frame in (("close", vti), ("adj", vti), ("splits", vti * 0)):
        frame.to_csv(vendor / f"{name}.csv")
    monkeypatch.setattr(stage2, "UNIVERSE_DIR", folder)
    (folder / "submissions").mkdir()
    for cik, code in ((1, "6021"), (2, "6331"), (3, "6411"), (4, "6199")):
        (folder / "submissions" / f"{cik}.json").write_text(json.dumps({"sic": code}))
    return folder, facts_dir, out


def test_universe_mapping_counts_missing_names_and_passes_exchange_and_symbol(universe):
    folder, _, out = universe
    companies, series, members, counts = stage2.load_universe(folder)
    assert list(members) == list(range(2012, 2025))
    dead = companies["DEADQ"]
    assert (dead["final_symbol"], dead["original_symbol"], dead["exchange"]) == ("DEADQ", "DEAD", "PINK")
    first = counts.iloc[0]
    assert (first.entries, first.no_price_series) == (17, 1)
    assert [companies[f"N{i:02d}"]["sic"] for i in (0, 1)] == ["6021", "6331"]
    assert stage2.load_universe(folder, "sector")[0]["N00"]["sic"] is None
    px = stage2.price_frames(series, out)
    assert max(px["adj"].index) == pd.Timestamp("2026-12-31") and min(px["adj"].index) >= pd.Timestamp("2000-01-01")
    # Tiingo's as-traded close comes back split-adjusted, with the split on its day
    np.testing.assert_allclose(px["close"]["N00"].dropna(), px["adj"]["N00"].dropna())
    assert px["splits"]["N00"][px["splits"]["N00"] > 0].tolist() == [2.0]


def test_stage2_run_and_select_write_the_preregistered_outputs(universe):
    folder, facts_dir, out = universe
    run.main(["--universe", "stage2", "--out", str(out), "--facts-dir", str(facts_dir)])
    panel = pd.read_csv(out / "panel.csv", keep_default_na=False, na_values=[""])
    uncapped = panel[panel["ticker"] == "NOSH"]
    assert len(uncapped) == 13 and set(uncapped["D1"]) == {UNKNOWN} and uncapped["market_cap"].isna().all()
    assert set(uncapped["composite_cur"]) != {"PASS"} and uncapped["fcf_sbc_yield"].isna().all()
    # bank and insurer by SIC although today's universe has no sector for them; brokers and credit not
    assert {t: bool(panel.loc[panel["ticker"] == t, "fin"].all()) for t in ("N00", "N01", "N02", "N03")} == {
        "N00": True, "N01": True, "N02": False, "N03": False,
    }  # fmt: skip
    cohorts = pd.read_csv(out / "cohorts.csv").set_index("year")
    # DEADQ is gone before year-ends 2018 on: counted with the name that has no series
    assert cohorts.loc[2017, "died_before_year_end"] == 0 and cohorts.loc[2018, "died_before_year_end"] == 1
    assert cohorts.loc[2018, "missing_rate"] == pytest.approx(2 / 17) and bool(cohorts.loc[2018, "flagged"])
    # the dead name stays in its last cohorts with a return; no 3y window past t = 2022 finishes
    assert panel.loc[(panel["ticker"] == "DEADQ") & (panel["year"] == 2017), "ret_3y"].notna().all()
    assert panel.loc[panel["year"] <= 2022, "ret_3y"].notna().all()
    assert panel.loc[panel["year"] >= 2023, "ret_3y"].isna().all()
    manifest = json.loads((out / "input_manifest.json").read_text())["inputs"]
    assert manifest["universe_history/universe.json"] and manifest["universe_history price cache manifest"]

    select.main(["--universe", "stage2", "--stage1", str(out), "--facts-dir", str(facts_dir)])
    text = (out / "select_report.md").read_text()
    assert "STAGE 2, pre-registered" in text and "NOT EVIDENCE" not in text
    assert "more than 5% of names have no price series or died before" in text and "| 2017 * |" in text
    assert "(flagged: 2012" in text
    assert "## Cohorts per year-end" in text and "394" in text
    gone = pd.read_csv(out / "select_delistings.csv")
    assert gone["ticker"].tolist() == ["DEADQ"] and "Q suffix" in gone["evidence"][0]
    assert "moved to PINK" in gone["evidence"][0]
    assert set(pd.read_csv(out / "coverage_by_year.csv")["rule"]) == {r.name for r in factors.REGISTRY}


def test_stage1_rows_still_drop_a_name_without_a_share_count():
    days = DAYS[DAYS <= "2017-12-31"]
    frame = pd.DataFrame({"X": 10.0}, index=days)
    px = {"close": frame, "adj": frame, "splits": frame * 0}
    log: list[dict] = []
    assert run.company_rows({"ticker": "X", "cik": 1}, stage2.NO_FACTS, px, [2015], {"history_start": {}}, log) == []
    assert log[0]["kind"] == "excluded"


def test_unpriced_names_are_split_into_dead_late_and_gap():
    days = pd.DatetimeIndex(["2014-06-30", "2016-06-30"])
    series = pd.Series(1.0, index=days)
    assert run._why_unpriced(series, pd.Timestamp("2013-12-31")) == run.LATE_START
    assert run._why_unpriced(series, pd.Timestamp("2015-12-31")) == run.GAP
    assert run._why_unpriced(series, pd.Timestamp("2017-12-31")) == run.DIED


@pytest.mark.parametrize(
    "sic,expected",
    [("6020", "Banks"), ("6036", "Banks"), ("6099", None), ("6199", None), ("6311", "Insurance"),
     ("6399", "Insurance"), ("6411", None)],
)  # fmt: skip
def test_sic_ranges(sic, expected):
    assert rules.sic_industry(sic) == expected
