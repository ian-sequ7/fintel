"""
Run the stage 1 backtest.

    .venv/bin/python -m backtest.run [--out <dir>] [--facts-dir <dir>] [--years 2012-2024]

Output goes to data/local/backtest/stage1 (gitignored) unless --out says otherwise.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

import pandas as pd

from adapters import sec_facts as sf
from backtest import delisting, outcomes, prices, report, rules
from backtest.pit import SHARE_SOURCES, pit_facts, shares_outstanding
from domain.policy_screen import load_config

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE = ROOT / "config" / "universe.json"
LOCAL = ROOT / "data" / "local"  # gitignored: the only place in the repo for vendor-derived output
DEFAULT_OUT = LOCAL / "backtest" / "stage1"
BENCHMARK = "VTI"
MIN_CAP = 10e9
PRICE_MAX_GAP_DAYS = 10


def load_facts(facts_dir: Path, cik: int) -> dict | None:
    """One company's facts, with predecessor CIKs merged (dei share counts included)."""
    paths = [facts_dir / f"CIK{c:010d}.json" for c in (cik, *sf.PREDECESSOR_CIKS.get(cik, []))]
    payloads = [json.loads(p.read_text()) for p in paths if p.exists()]
    if not payloads:
        return None
    merged = sf.merge_company_facts(*payloads)
    if len(payloads) > 1:
        merged["facts"]["dei"] = sf.merge_taxonomy("dei", *payloads)
    return merged


def company_rows(
    company: dict, facts: dict, px: dict[str, pd.DataFrame], years: list[int], cfg: dict, log: list[dict]
) -> list[dict]:
    """One row per year-end at which the company was in the universe."""
    ticker = company["ticker"]

    def note(kind: str, year: int | None, reason: str) -> None:
        log.append({"kind": kind, "ticker": ticker, "year": year, "reason": reason})

    close, adj = px["close"][ticker].dropna(), px["adj"][ticker].dropna()
    s = px["splits"][ticker].fillna(0)
    splits = [(d.date().isoformat(), float(r)) for d, r in s[s > 0].items()]
    if start := cfg.get("history_start", {}).get(ticker):
        close, adj = close[close.index >= start], adj[adj.index >= start]
    market = px["adj"][BENCHMARK].dropna() if BENCHMARK in px["adj"] else None
    haircut = 0.0
    if market is not None and outcomes.ended(adj, market):
        gone = delisting.classify(ticker, adj, close, company.get("final_symbol"), company.get("exchange"))
        haircut = gone.haircut()
        note("delisted", None, f"{gone.kind}: {gone.evidence}; last {gone.last_date} at {gone.last_price:g}")
    rows = []
    for year in years:
        as_of = dt.date(year, 12, 31)
        cut = pd.Timestamp(as_of)
        hist, raw = adj[:cut], close[:cut]
        if raw.empty or (cut - raw.index[-1]).days > PRICE_MAX_GAP_DAYS:
            note("excluded", year, "no price at year-end (not listed yet)")
            continue
        pit = pit_facts(facts, as_of)
        shares = shares_outstanding(pit, as_of)
        if shares is None:
            filed = pit["facts"].get("us-gaap")
            note("excluded", year, report.NO_SHARES if filed else "no filings under this CIK yet (new or reorganized registrant)")
            continue
        count, count_date, source = shares
        # Yahoo's close is adjusted for every later split; undo those made after the count date.
        cap = float(raw.iloc[-1]) * count * sf.split_factor(count_date, "9999-12-31", splits)
        if source != ":".join(SHARE_SOURCES[0]):
            note("fallback", year, f"share count from {source}")
        if cap < MIN_CAP:
            note("excluded", year, "market cap below $10B")
            continue
        row = rules.evaluate(
            ticker, pit, company["cik"], as_of,
            list(zip(hist.index.to_pydatetime(), hist.tolist())),
            cap, [(d, r) for d, r in splits if d <= as_of.isoformat()], company.get("sector"), cfg,
        )  # fmt: skip
        row |= {"ticker": ticker, "year": year, "market_cap": cap}
        for h in outcomes.HORIZONS:
            row[f"ret_{h}y"] = outcomes.forward_return(adj, year, h, market, haircut)
        rows.append(row)
    return rows


def run(out: Path, facts_dir: Path, years: list[int]) -> None:
    cfg = load_config()
    universe = json.loads(UNIVERSE.read_text())["tickers"]
    log: list[dict] = []
    companies = []
    for c in universe:
        if not c.get("primary", True):
            reason = "secondary share class"
        elif c.get("foreign"):
            reason = "foreign filer"
        elif not c.get("cik"):
            reason = "no CIK in universe"
        elif not (facts_dir / f"CIK{c['cik']:010d}.json").exists():
            reason = "no cached companyfacts"
        else:
            companies.append(c)
            continue
        log.append({"kind": "excluded", "ticker": c["ticker"], "year": None, "reason": reason})
    if not companies:
        raise SystemExit(f"no companyfacts for any universe ticker in {facts_dir}")

    px = prices.load([c["ticker"] for c in companies] + [BENCHMARK])
    vti = px["adj"][BENCHMARK]
    rows: list[dict] = []
    for i, c in enumerate(companies, 1):
        if c["ticker"] not in px["adj"].columns:
            log.append({"kind": "excluded", "ticker": c["ticker"], "year": None, "reason": "no Yahoo prices"})
            continue
        rows += company_rows(c, load_facts(facts_dir, c["cik"]), px, years, cfg, log)
        if i % 50 == 0:
            print(f"{i}/{len(companies)} companies")

    by_year: dict[int, list[dict]] = {}
    for r in rows:
        by_year.setdefault(r["year"], []).append(r)
    for group in by_year.values():
        rules.add_cross_sectional(group)

    panel = pd.DataFrame(rows).sort_values(["year", "ticker"])
    for h in outcomes.HORIZONS:
        panel[f"vti_{h}y"] = panel["year"].map(lambda y: outcomes.forward_return(vti, y, h))
    panel["winner"] = outcomes.mark_winners(panel)
    yearly = outcomes.per_year(panel, list(report.LABELS))
    summary = report.summarize(yearly)
    logdf = pd.DataFrame(log)
    coverage = (
        panel.groupby("year")
        .agg(names=("ticker", "size"), with_1y=("ret_1y", "count"), with_3y=("ret_3y", "count"), banks_insurers=("fin", "sum"))
        .reset_index()
    )
    fallbacks = logdf[logdf["kind"] == "fallback"].groupby("year").size()
    coverage["share_fallbacks"] = coverage["year"].map(fallbacks).fillna(0).astype(int)

    n_facts = len(companies)
    total = sum(c.get("primary", True) and not c.get("foreign") for c in universe)
    meta = {
        "source": "config/universe.json",
        "n_tickers": panel["ticker"].nunique(),
        "years": f"{panel['year'].min()}-{panel['year'].max()}",
        "name_years": len(panel),
        "eligible": total,
        "cached": n_facts,
        "first": panel["year"].min(),
        "last": panel["year"].max(),
        "names_first": int((panel["year"] == panel["year"].min()).sum()),
        "names_last": int((panel["year"] == panel["year"].max()).sum()),
        "pilot": (
            f"**PILOT:** companyfacts exist for only {n_facts} of {total} eligible universe tickers. The cached set "
            "was chosen by the live screen (recent growth names), which adds selection bias on top of survivorship."
            if n_facts < 0.9 * total
            else f"Companyfacts for {n_facts} of {total} eligible universe tickers."
        ),
        "ranked": int(panel.get("rank_legs", pd.Series(dtype=float)).count()),
        "one_leg": int((panel.get("rank_legs") == 1).sum()),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report.render(yearly, summary, coverage, logdf, meta))
    for name, df in (("panel", panel), ("per_year", yearly), ("summary", summary), ("coverage", coverage), ("log", logdf)):
        df.to_csv(out / f"{name}.csv", index=False)
    print(f"{meta['n_tickers']} tickers, {len(panel)} name-years -> {out / 'report.md'}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--facts-dir", type=Path, default=sf.CACHE_DIR)
    ap.add_argument("--years", default="2012-2024")
    a = ap.parse_args(argv)
    out = a.out.expanduser().resolve()
    if out.is_relative_to(ROOT) and not out.is_relative_to(LOCAL):
        ap.error("inside the repository --out must be under data/local/: results contain vendor-derived data")
    first, last = (int(y) for y in a.years.split("-"))
    run(out, a.facts_dir.expanduser(), list(range(first, last + 1)))


if __name__ == "__main__":
    main()
