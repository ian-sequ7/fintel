"""SEC frames dei/EntityPublicFloat: parsing and the large-company pre-filter."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config

FRAME_URL = (
    "https://data.sec.gov/api/xbrl/frames/dei/EntityPublicFloat/USD/{period}.json"
)
_PERIOD = re.compile(r"CY(\d{4})Q[1-4]I")


def periods(years=config.YEARS) -> list[str]:
    # All four quarters: float is dated at the filer's fiscal Q2, so Q2I alone would
    # miss every company whose fiscal year is not the calendar year (AAPL, MSFT, WMT).
    return [f"CY{y}Q{q}I" for y in years for q in range(1, 5)]


@dataclass
class Filer:
    cik: int
    name: str = ""
    floats: dict[int, float] = field(default_factory=dict)  # year -> largest float seen
    first_year: int | None = None  # first / last year with a listed-size float
    last_year: int | None = None
    accns: list[str] = field(default_factory=list)  # newest period first
    facts: list[tuple[str, str, float]] = field(
        default_factory=list
    )  # (end, accn, float)


def load_filers(frames_dir: Path) -> tuple[dict[int, Filer], int]:
    """Merge cached frames. Returns (filers by CIK, number of unit-error values dropped)."""
    filers: dict[int, Filer] = {}
    dropped = 0
    for path in sorted(frames_dir.glob("CY*.json")):
        m = _PERIOD.fullmatch(path.stem)
        if not m:
            continue
        year = int(m.group(1))
        for row in json.loads(path.read_text())["data"]:
            val = float(row["val"])
            if val > config.FLOAT_MAX:
                dropped += 1
                continue
            if val < config.FLOAT_LISTED_MIN:
                continue
            f = filers.setdefault(row["cik"], Filer(row["cik"]))
            f.name = row["entityName"]  # paths sort by period, so the newest name wins
            f.floats[year] = max(val, f.floats.get(year, 0.0))
            f.first_year = min(year, f.first_year or year)
            f.last_year = max(year, f.last_year or year)
            f.facts.append((row["end"], row["accn"], val))
    for f in filers.values():
        f.facts.sort()
        f.accns = list(dict.fromkeys(a for _, a, _ in reversed(f.facts)))
    return filers, dropped


def prefilter(
    filers: dict[int, Filer], threshold: float = config.FLOAT_THRESHOLD
) -> list[Filer]:
    return [
        f for f in filers.values() if any(v >= threshold for v in f.floats.values())
    ]
