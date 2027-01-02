"""Bring universe.json in line with what was actually fetched."""

from __future__ import annotations

import json
from pathlib import Path

from .files import write_atomic
from .prices import tiingo_path
from .yahoo import yahoo_path


def apply(records: list[dict], data_dir: Path) -> int:
    """Unmatch entries whose every fetched series was rejected. Returns how many.

    An entry with a usable series records the source that is read. To retry a rejected one,
    delete its cached price file and build again.
    """
    rejected = 0
    for e in records:
        if not e["ticker"]:
            continue
        key = (data_dir, e["ticker"], e["first_price_date"])
        paths = [("tiingo", tiingo_path(*key))]
        if not e["delisted"]:
            paths.insert(0, ("yahoo", yahoo_path(*key)))
        cached = [
            (src, json.loads(p.read_text())["status"]) for src, p in paths if p.exists()
        ]
        usable = [src for src, status in cached if status == "ok"]
        if usable:
            e["price_source"] = usable[0]
        elif cached:
            rejected += 1
            e.update(
                rejected_ticker=e["ticker"],
                ticker=None,
                ticker_source=None,
                first_price_date=None,
                last_price_date=None,
                price_source=None,
                partial_coverage=False,
                rejected_because=", ".join(
                    f"{src}: {status}" for src, status in cached
                ),
            )
    return rejected


def reconcile(data_dir: Path) -> int:
    """Apply to the built universe.json after a fetch."""
    path = data_dir / "universe.json"
    built = json.loads(path.read_text())
    rejected = apply(built["entries"], data_dir)
    write_atomic(path, json.dumps(built, indent=1))
    return rejected
