"""Offline build: cached downloads -> universe.json and review.csv."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

from . import alphavantage, bridge, config, reconcile, sources, yahoo
from .files import write_atomic
from .frames import load_assets, load_filers, prefilter

REVIEW_COLUMNS = [
    "cik",
    "name",
    "first_year",
    "last_year",
    "max_float_bn",
    "suggested_ticker",
    "source",
    "confidence",
    "tiingo_start",
    "tiingo_end",
    "note",
]


def build(
    data_dir: Path = config.DATA_DIR, threshold: float = config.FLOAT_THRESHOLD
) -> dict:
    filers, dropped = load_filers(data_dir / "frames", load_assets(data_dir / "assets"))
    listings = bridge.load_listings(data_dir / "supported_tickers.zip")
    current = sources.load_current(data_dir)
    hints = sources.load_hints(data_dir)
    overrides = sources.load_overrides(data_dir)
    filed = sources.load_filed(data_dir)
    evidence = sources.load_evidence(data_dir)
    unknown = sorted(set(overrides) - set(filers))
    if unknown:
        raise ValueError(f"overrides.csv: unknown CIK {unknown}")
    as_of = max(x.end for rows in listings.values() for x in rows)

    records, review = [], []
    large = sorted(prefilter(filers, threshold), key=lambda x: -max(x.floats.values()))
    av = alphavantage.by_name(alphavantage.load_rows(data_dir / "av"))
    for f in large:
        f.filed_dates = sorted(d for _, accn, _ in f.facts if (d := filed.get(accn)))
    funds = {c for c, e in evidence.items() if e["sic"] == config.COMMODITY_FUND_SIC}
    large = [f for f in large if f.cik not in funds]
    matched = {
        f.cik: bridge.match(f, listings, current, hints, overrides, evidence, as_of, av)
        for f in large
    }
    _demote_shared_prefix(matched, hints)
    _demote_shared(matched)
    for f in large:
        matches = matched[f.cik]
        best = matches[0] if matches else None
        ok = best is not None and best.accepted
        listing = best.listing if ok else None
        records.append(
            {
                "cik": f.cik,
                "name": f.name,
                "ticker": listing.symbol if ok else None,
                "ticker_source": best.source if ok else None,
                "match_confidence": best.confidence if best else 0.0,
                "first_price_date": listing.start.isoformat() if ok else None,
                "last_price_date": listing.end.isoformat() if ok else None,
                "delisted": (
                    (as_of - listing.end).days > config.DELISTED_AFTER_DAYS
                    if ok
                    else f.cik not in current
                ),
                "floats": {str(y): v for y, v in sorted(f.floats.items())},
                "first_year": f.first_year,
                "last_year": f.last_year,
                "partial_coverage": ok and best.partial,
                "price_source": None
                if not ok
                else "tiingo"
                if (as_of - listing.end).days > config.DELISTED_AFTER_DAYS
                else "yahoo",
                "rescaled": [{"end": end, "as_filed": v} for end, v in f.rescaled],
                "later_checked": f.later_checked,
                "facts": [
                    {"end": end, "filed": filed.get(accn), "val": v}
                    for end, accn, v in f.facts
                ],
            }
        )
        if ok:
            continue
        base = {
            "cik": f.cik,
            "name": f.name,
            "first_year": f.first_year,
            "last_year": f.last_year,
            "max_float_bn": round(max(f.floats.values()) / 1e9, 1),
        }
        reused = bridge.rejected_symbols(f, listings, current, hints)
        note = f"dates do not fit: {' '.join(reused)}" if reused else ""
        for m in matches or [None]:
            row = dict(base, note=note)
            if m:
                row.update(
                    suggested_ticker=m.listing.symbol,
                    source=m.source,
                    confidence=m.confidence,
                    tiingo_start=m.listing.start,
                    tiingo_end=m.listing.end,
                    note="; ".join(filter(None, [m.note, note])),
                )
            review.append(row)

    warnings = []
    if evidence and not any("former_names" in e for e in evidence.values()):
        warnings.append(
            "no cached submission has former_names: run scripts/universe_history_fetch_frames.py, "
            "or renamed companies cannot match Alpha Vantage"
        )
    yahoo.prune(data_dir, records)
    rejected = reconcile.apply(records, data_dir)
    result = {
        "warnings": warnings,
        "rejected_after_fetch": rejected,
        "built": dt.date.today().isoformat(),
        "tiingo_as_of": as_of.isoformat(),
        "threshold": threshold,
        "unit_errors_dropped": dropped,
        "entries": records,
    }
    write_atomic(data_dir / "universe.json", json.dumps(result, indent=1))
    buf = io.StringIO()
    w = csv.DictWriter(buf, REVIEW_COLUMNS)
    w.writeheader()
    w.writerows(review)
    write_atomic(data_dir / "review.csv", buf.getvalue())
    return result


def _demote_shared_prefix(
    matched: dict[int, list[bridge.Match]], hints: dict[int, dict]
) -> None:
    """A combined parent and subsidiary filing names only one of them, usually the parent."""
    carriers = Counter(
        s for h in hints.values() for s in set(h.get("filing_symbols", []))
    )
    for cik, matches in matched.items():
        best = matches[0] if matches else None
        if best and best.accepted and best.source == "filing_name":
            if any(carriers[s] > 1 for s in hints[cik]["filing_symbols"]):
                note = "another filer's files carry the same prefix"
                matched[cik] = [replace(best, confidence=bridge.REVIEW, note=note)]


def _demote_shared(matched: dict[int, list[bridge.Match]]) -> None:
    """Send every automatic claim on a listing that several CIKs claim to review."""
    claims: dict[tuple, list[int]] = {}
    for cik, matches in matched.items():
        if matches and matches[0].accepted:
            listing = matches[0].listing
            claims.setdefault((listing.symbol, listing.start, listing.end), []).append(
                cik
            )
    for ciks in claims.values():
        if len(ciks) < 2:
            continue
        for cik in ciks:
            best = matched[cik][0]
            if best.source != "override":
                others = " ".join(str(c) for c in ciks if c != cik)
                note = f"also claimed by CIK {others}"
                matched[cik] = [replace(best, confidence=bridge.REVIEW, note=note)]


def summarize(result: dict) -> str:
    entries, threshold = result["entries"], result["threshold"]
    lines = [
        f"Candidates: {len(entries)} (float >= ${threshold / 1e9:g}B in some year); "
        f"unit errors dropped: {result['unit_errors_dropped']}",
        "year  large  delisted  matched",
    ]
    for year in config.YEARS:
        rows = [e for e in entries if e["floats"].get(str(year), 0) >= threshold]
        lines.append(
            f"{year}  {len(rows):5d}  {sum(e['delisted'] for e in rows):8d}  "
            f"{sum(e['ticker'] is not None for e in rows):7d}"
        )
    dead = sum(e["delisted"] for e in entries)
    lines.append(f"Delisted: {dead}, alive: {len(entries) - dead}")
    buckets = Counter(
        "accepted >=0.9"
        if e["match_confidence"] >= 0.9 and e["ticker"]
        else "accepted 0.75-0.9"
        if e["ticker"]
        else "review (unaccepted suggestion)"
        if e["match_confidence"] > 0
        else "no match"
        for e in entries
    )
    lines += [f"  {k}: {v}" for k, v in sorted(buckets.items())]
    undated = sum(f["filed"] is None for e in entries for f in e["facts"])
    lines.append(
        f"Float facts with no filing date (hidden from large_universe): {undated}"
    )
    by_source = Counter(e["ticker_source"] for e in entries if e["ticker"])
    lines.append(f"Accepted by source: {dict(by_source)}")
    rescaled = [e for e in entries if e["rescaled"]]
    lines.append(
        f"Floats rescaled: {sum(len(e['rescaled']) for e in rescaled)} "
        f"at {len(rescaled)} candidates; unit checks that used later years: "
        f"{sum(e['later_checked'] for e in entries)}"
    )
    partial = sum(e["partial_coverage"] for e in entries)
    lines.append(f"Accepted with partial price coverage: {partial}")
    symbols = {(e["ticker"], e["first_price_date"]) for e in entries if e["ticker"]}
    dead_symbols = {e["ticker"] for e in entries if e["ticker"] and e["delisted"]}
    lines.append(
        f"Symbols that will use Tiingo quota: {len(symbols)} "
        f"({len(dead_symbols)} delisted)"
    )
    if result.get("rejected_after_fetch"):
        lines.append(
            f"Unmatched because every fetched series was rejected: {result['rejected_after_fetch']}"
        )
    lines += [f"WARNING: {w}" for w in result.get("warnings", [])]
    return "\n".join(lines)
