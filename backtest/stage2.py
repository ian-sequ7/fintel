"""
Stage 2 data plumbing: the pre-registered primary universe (docs/preregistration.md).

Year-end t holds `universe_history.large_universe(t + 1)`, intersected with D1 where the market cap
can be computed; a name whose cap cannot be computed is kept with D1 UNKNOWN. Rules, cutoffs,
selection and verdicts are the Stage 1 code; this module only supplies names, prices and counts.

    python scripts/fetch_companyfacts_bulk.py --universe stage2
    python -m backtest.run --universe stage2
    python -m backtest.select --universe stage2

Banks and insurers are detected from SEC SIC codes; `--bank-detection sector` on both commands is the
pre-registered sensitivity that uses today's sector labels, as Stage 1 does.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from backtest import delisting, factors, outcomes, prices, rules, run
from domain.policy_screen import load_config
from universe_history import api, bridge, sources
from universe_history import config as universe_config

OUT = run.LOCAL / "backtest_stage2"
FACTS_DIR = OUT / "sec_facts"
UNIVERSE_DIR = universe_config.DATA_DIR
YEAR_ENDS = range(2012, 2025)  # entries large_universe(2013) to large_universe(2025)
PRICES_END = pd.Timestamp("2026-12-31")  # later data would finish windows that were not pre-registered
MISSING_PRICE_FLAG = 0.05
NO_FACTS = {"facts": {}}


def default_out(bank_detection: str) -> Path:
    return OUT if bank_detection == "sic" else OUT.with_name(f"{OUT.name}_sector")


def vendor_dir(out: Path) -> Path:
    """The benchmark's Yahoo cache for a Stage 2 run, apart from the Stage 1 one."""
    return out / "yahoo"


def read_series(entry: api.Entry, universe_dir: Path) -> pd.DataFrame:
    """close (split-adjusted, as Stage 1 uses), adj and splits of one entry; empty if it has no
    usable series. Dates run from prices.START to PRICES_END."""
    adj = api.load_prices(entry, universe_dir)
    if not adj:
        return pd.DataFrame(columns=["close", "adj", "splits"])
    path = api.price_path(universe_dir, entry.ticker, entry.first_price_date.isoformat())
    rows = [r for r in json.loads(path.read_text())["rows"] if r.get("adjClose") is not None]
    frame = pd.DataFrame(
        {
            "close": [r.get("close") for r in rows],
            "adj": [value for _, value in adj],
            "splits": [r.get("splitFactor") or 1.0 for r in rows],
        },
        index=pd.DatetimeIndex([day for day, _ in adj]),
    ).astype(float)
    frame = frame[(frame.index >= prices.START) & (frame.index <= PRICES_END)]
    # Tiingo's close is as traded: divide out every later split
    later = frame["splits"][::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    frame["close"] = frame["close"] / later
    frame["splits"] = frame["splits"].where(frame["splits"] != 1.0, 0.0)
    return frame


def _original_symbol(entry: api.Entry, hinted: list[str]) -> str:
    """The symbol before a bankruptcy Q was appended, as the universe build saw it."""
    return next((s for s in map(bridge.normalize_symbol, hinted) if s + "Q" == entry.ticker), entry.ticker)


def load_universe(universe_dir: Path, bank_detection: str = "sic") -> tuple[dict, dict, dict, pd.DataFrame]:
    """(companies by panel ticker, their price series, names per year-end, per-year-end counts).

    A panel ticker is the price symbol, with "#cik" added when two companies used it. Entries with
    no price series at all cannot be held; they are only counted."""
    sectors = {c["cik"]: c.get("sector") for c in json.loads(run.UNIVERSE.read_text())["tickers"] if c.get("cik")}
    listings = bridge.load_listings(universe_dir / "supported_tickers.zip")
    hints = sources.load_hints(universe_dir)
    current = sources.load_current(universe_dir)
    # the latest code the SEC shows, not the one in force at each year-end
    sic = {cik: str(e.get("sic") or "") for cik, e in sources.load_evidence(universe_dir).items()}
    companies: dict[str, dict] = {}
    series: dict[str, pd.DataFrame] = {}
    keys: dict[int, str | None] = {}
    members: dict[int, list[str]] = {}
    counts = []
    for year in YEAR_ENDS:
        entries = api.large_universe(year + 1, data_dir=universe_dir)
        for e in entries:
            if e.cik in keys:
                continue
            frame = read_series(e, universe_dir)
            if frame.empty:
                keys[e.cik] = None
                continue
            key = e.ticker if e.ticker not in companies else f"{e.ticker}#{e.cik}"
            hint = hints.get(e.cik, {})
            hinted = [*current.get(e.cik, []), *hint.get("cover_symbols", []), *hint.get("filing_symbols", [])]
            exchange = next(
                (x.exchange for x in listings.get(e.ticker, []) if x.start == e.first_price_date), None
            )  # fmt: skip
            companies[key] = {
                "ticker": key,
                "cik": e.cik,
                "sector": sectors.get(e.cik),
                "final_symbol": e.ticker,
                "original_symbol": _original_symbol(e, hinted),
                "exchange": exchange or None,
                "sic": (sic.get(e.cik) or None) if bank_detection == "sic" else None,
            }
            series[key], keys[e.cik] = frame, key
        held = [keys[e.cik] for e in entries if keys[e.cik]]
        missing = len(entries) - len(held)
        members[year] = held
        counts.append(
            {"year": year, "entries": len(entries), "no_price_series": missing,
             "without_exchange": sum(companies[k]["exchange"] is None for k in held)}
        )  # fmt: skip
    return companies, series, members, pd.DataFrame(counts)


def price_frames(series: dict[str, pd.DataFrame], out: Path) -> dict[str, pd.DataFrame]:
    """{"close"|"adj"|"splits": date x panel ticker}, with the benchmark, as prices.load gives."""
    bench = prices.load([run.BENCHMARK], vendor_dir(out))
    px = {}
    for field in ("close", "adj", "splits"):
        names = pd.DataFrame({key: frame[field] for key, frame in series.items()})
        index = bench[field][[run.BENCHMARK]]
        px[field] = pd.concat([names, index[index.index <= PRICES_END]], axis=1).sort_index()
    px["splits"] = px["splits"].fillna(0.0)
    return px


def build_panel(out: Path, facts_dir: Path, universe_dir: Path, bank_detection: str = "sic") -> None:
    """Write panel.csv (the Stage 1 columns), log.csv, companies.json and cohorts.csv."""
    cfg = load_config()
    companies, series, members, counts = load_universe(universe_dir, bank_detection)
    px = price_frames(series, out)
    log: list[dict] = []
    rows: list[dict] = []
    for i, (key, company) in enumerate(companies.items(), 1):
        years = [y for y, held in members.items() if key in held]
        facts = run.load_facts(facts_dir, company["cik"])
        if facts is None:
            log.append({"kind": "no_facts", "ticker": key, "year": None, "reason": "no cached companyfacts"})
        rows += run.company_rows(company, facts or NO_FACTS, px, years, cfg, log, keep_uncapped=True)
        if i % 50 == 0:
            print(f"{i}/{len(companies)} companies")
    if not rows:
        raise SystemExit("no name could be held in any year: check the universe and price caches")
    by_year: dict[int, list[dict]] = {}
    for r in rows:
        by_year.setdefault(r["year"], []).append(r)
    for group in by_year.values():
        rules.add_cross_sectional(group)

    panel = pd.DataFrame(rows).sort_values(["year", "ticker"])
    market = px["adj"][run.BENCHMARK]
    for h in outcomes.HORIZONS:
        panel[f"vti_{h}y"] = panel["year"].map(lambda y: outcomes.forward_return(market, y, h))
    panel["winner"] = outcomes.mark_winners(panel)

    logdf = pd.DataFrame(log, columns=["kind", "ticker", "year", "reason"])
    for column, kind, reason in (
        ("died_before_year_end", "excluded", run.DIED),
        ("starts_after_year_end", "excluded", run.LATE_START),
        ("gap_at_year_end", "excluded", run.GAP),
        ("below_d1", "excluded", "market cap below $10B"),
        ("cap_unknown", "cap_unknown", ""),
    ):
        match = logdf[(logdf["kind"] == kind) & logdf["reason"].str.startswith(reason)].groupby("year").size()
        counts[column] = counts["year"].map(match).fillna(0).astype(int)
    counts["in_panel"] = counts["year"].map(panel.groupby("year").size()).fillna(0).astype(int)
    unheld = counts["no_price_series"] + counts["died_before_year_end"]
    counts["missing_rate"] = (unheld / counts["entries"]).fillna(0.0)
    counts["flagged"] = counts["missing_rate"] > MISSING_PRICE_FLAG

    out.mkdir(parents=True, exist_ok=True)
    panel.to_csv(out / "panel.csv", index=False)
    logdf.to_csv(out / "log.csv", index=False)
    counts.to_csv(out / "cohorts.csv", index=False)
    (out / "companies.json").write_text(json.dumps(companies, indent=1))
    print(f"{panel['ticker'].nunique()} names, {len(panel)} name-years -> {out / 'panel.csv'}")


def load_panel(
    out: Path, facts_dir: Path, universe_dir: Path, bank_detection: str = "sic"
) -> tuple[pd.DataFrame, dict, dict]:
    """Stage 2 counterpart of select.load_panel."""
    panel = pd.read_csv(out / "panel.csv", keep_default_na=False, na_values=[""])
    companies, series, _, _ = load_universe(universe_dir, bank_detection)
    if companies != json.loads((out / "companies.json").read_text()):
        raise SystemExit("the universe cache changed since backtest.run: rebuild the panel")
    px = price_frames(series, out)
    panel = factors.add_values(
        panel, px, companies, lambda cik: run.load_facts(facts_dir, cik) or NO_FACTS, load_config()
    )
    held = {t: companies[t] for t in panel["ticker"].unique()}
    return panel, px, delisting.find(px, run.BENCHMARK, held)


def report_meta(out: Path) -> dict:
    """The parts of select_report.md that differ from Stage 1: what the sample is and its counts."""
    counts = pd.read_csv(out / "cohorts.csv")
    flagged = [int(y) for y in counts.loc[counts["flagged"], "year"]]
    return {
        "source": "universe_history.large_universe (pre-registered primary universe)",
        "banner": (
            "> STAGE 2, pre-registered (docs/preregistration.md). Companies that were large as known at each "
            "year-end, including ones that later delisted. Survivorship is reduced, not removed (see the counts "
            "below), and this is not an independent sample: the design was chosen on Stage 1, over the same years."
        ),
        "bias_note": "Missing price series and missing vendor delisting returns still bias the sample upward.",
        "caveat": "This is about this sample. Any change made after reading it is a new trial.",
        "universe_note": (
            "Year-end t holds `universe_history.large_universe(t + 1)` intersected with D1 where the market cap "
            "can be computed."
        ),
        "limits_note": "The known proxies in docs/preregistration.md all apply.",
        "flagged": flagged,
        "cohorts": counts,
    }
