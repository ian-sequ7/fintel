"""
Point-in-time views of SEC companyfacts: only what had been filed by `as_of`.

adapters/sec_facts extraction keeps the latest-filed value per period, so filtering on `filed`
BEFORE extraction yields the value as it was known then (restatements filed later vanish).
"""

from __future__ import annotations

import datetime as dt

SHARES_MAX_AGE_DAYS = 400  # an older cover count is too stale to size a company
SHARE_SOURCES = (
    ("dei", "EntityCommonStockSharesOutstanding"),
    ("us-gaap", "CommonStockSharesOutstanding"),
    ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),  # multi-class filers
)


def pit_facts(facts: dict, as_of: dt.date) -> dict:
    """companyfacts payload without any fact filed after `as_of` (or with no filing date)."""
    cut = as_of.isoformat()
    out: dict = {}
    for taxonomy, tags in facts.get("facts", {}).items():
        for tag, body in tags.items():
            units = {
                u: kept
                for u, rows in body.get("units", {}).items()
                if (kept := [r for r in rows if r.get("filed") and r["filed"] <= cut])
            }
            if units:
                out.setdefault(taxonomy, {})[tag] = {"units": units}
    return {**facts, "facts": out}


def shares_outstanding(pit: dict, as_of: dt.date) -> tuple[float, str, str] | None:
    """(shares, split-basis date, source tag) from the latest filing; `pit` must already be PIT.

    A dei cover count is on the share basis of its own date. us-gaap figures are restated for
    splits up to the day they are filed, so their basis is the filing date."""
    for taxonomy, tag in SHARE_SOURCES:
        rows = pit.get("facts", {}).get(taxonomy, {}).get(tag, {}).get("units", {}).get("shares", [])
        rows = [r for r in rows if r.get("val", 0) > 0]
        if not rows:
            continue
        # latest filing, latest period, then the shortest span (a quarter over year-to-date)
        r = max(rows, key=lambda r: (r["filed"], r["end"], r.get("start", "")))
        if (as_of - dt.date.fromisoformat(r["end"])).days <= SHARES_MAX_AGE_DAYS:
            basis = r["end"] if taxonomy == "dei" else r["filed"]
            return float(r["val"]), basis, f"{taxonomy}:{tag}"
    return None
