"""Offline build: cached downloads -> universe.json and review.csv."""

from __future__ import annotations

import csv
import datetime as dt
import json
from collections import Counter
from pathlib import Path

from . import bridge, config, sources
from .frames import load_filers, prefilter

DELISTED_AFTER_DAYS = 30
REVIEW_COLUMNS = ["cik", "name", "first_year", "last_year", "max_float_bn", "suggested_ticker",
                  "source", "confidence", "tiingo_start", "tiingo_end", "note"]


def build(data_dir: Path = config.DATA_DIR, threshold: float = config.FLOAT_THRESHOLD) -> dict:
    filers, dropped = load_filers(data_dir / "frames")
    listings = bridge.load_listings(data_dir / "supported_tickers.zip")
    current = sources.load_current(data_dir)
    hints = sources.load_hints(data_dir)
    overrides = sources.load_overrides(data_dir)
    as_of = max(x.end for rows in listings.values() for x in rows)

    records, review = [], []
    for f in sorted(prefilter(filers, threshold), key=lambda x: -max(x.floats.values())):
        matches = bridge.match(f, listings, current, hints, overrides)
        best = matches[0] if matches else None
        ok = best is not None and best.accepted
        listing = best.listing if ok else None
        records.append({
            "cik": f.cik,
            "name": f.name,
            "ticker": listing.symbol if ok else None,
            "ticker_source": best.source if ok else None,
            "match_confidence": best.confidence if best else 0.0,
            "first_price_date": listing.start.isoformat() if ok else None,
            "last_price_date": listing.end.isoformat() if ok else None,
            "delisted": ((as_of - listing.end).days > DELISTED_AFTER_DAYS
                         if ok else f.cik not in current),
            "floats": {str(y): v for y, v in sorted(f.floats.items())},
        })
        if ok:
            continue
        base = {"cik": f.cik, "name": f.name, "first_year": f.first_year,
                "last_year": f.last_year, "max_float_bn": round(max(f.floats.values()) / 1e9, 1)}
        reused = bridge.rejected_symbols(f, listings, current, hints)
        note = f"dates do not fit: {' '.join(reused)}" if reused else ""
        for m in matches or [None]:
            row = dict(base, note=note)
            if m:
                row.update(suggested_ticker=m.listing.symbol, source=m.source,
                           confidence=m.confidence, tiingo_start=m.listing.start,
                           tiingo_end=m.listing.end,
                           note="; ".join(filter(None, [m.note, note])))
            review.append(row)

    result = {"built": dt.date.today().isoformat(), "tiingo_as_of": as_of.isoformat(),
              "threshold": threshold, "unit_errors_dropped": dropped, "entries": records}
    (data_dir / "universe.json").write_text(json.dumps(result, indent=1))
    with (data_dir / "review.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, REVIEW_COLUMNS)
        w.writeheader()
        w.writerows(review)
    return result


def summarize(result: dict) -> str:
    entries, threshold = result["entries"], result["threshold"]
    lines = [f"Candidates: {len(entries)} (float >= ${threshold / 1e9:g}B in some year); "
             f"unit errors dropped: {result['unit_errors_dropped']}",
             "year  large  delisted  matched"]
    for year in config.YEARS:
        rows = [e for e in entries if e["floats"].get(str(year), 0) >= threshold]
        lines.append(f"{year}  {len(rows):5d}  {sum(e['delisted'] for e in rows):8d}  "
                     f"{sum(e['ticker'] is not None for e in rows):7d}")
    dead = sum(e["delisted"] for e in entries)
    lines.append(f"Delisted: {dead}, alive: {len(entries) - dead}")
    buckets = Counter(
        "accepted >=0.9" if e["match_confidence"] >= 0.9 and e["ticker"] else
        "accepted 0.75-0.9" if e["ticker"] else
        "review (unaccepted suggestion)" if e["match_confidence"] > 0 else "no match"
        for e in entries)
    lines += [f"  {k}: {v}" for k, v in sorted(buckets.items())]
    by_source = Counter(e["ticker_source"] for e in entries if e["ticker"])
    lines.append(f"Accepted by source: {dict(by_source)}")
    symbols = {(e["ticker"], e["first_price_date"]) for e in entries if e["ticker"]}
    dead_symbols = {e["ticker"] for e in entries if e["ticker"] and e["delisted"]}
    lines.append(f"Symbols that will use Tiingo quota: {len(symbols)} "
                 f"({len(dead_symbols)} delisted)")
    return "\n".join(lines)
