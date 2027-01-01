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
ASSETS_URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/{period}.json"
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


def load_assets(assets_dir: Path) -> dict[int, float]:
    """Largest total assets each filer reported in any cached frame."""
    out: dict[int, float] = {}
    for path in sorted(assets_dir.glob("CY*.json")):
        for row in json.loads(path.read_text())["data"]:
            out[row["cik"]] = max(float(row["val"]), out.get(row["cik"], 0.0))
    return out


def _scale_errors(values: list[float], assets: float | None) -> set[float]:
    ranked = sorted(values)
    cut = next(
        (b for a, b in zip(ranked, ranked[1:]) if b >= a * config.SCALE_GAP), None
    )
    upper = [v for v in ranked if cut and v >= cut]
    if not assets:  # nothing to check against: trust whichever group is larger
        return set(upper) if len(upper) <= len(ranked) / 2 else set()
    return {
        v
        for v in ranked
        if v > assets * config.ANY_ASSET_MULTIPLE
        or (v in upper and v > assets * config.GAP_ASSET_MULTIPLE)
    }


def load_filers(
    frames_dir: Path, assets: dict[int, float] | None = None
) -> tuple[dict[int, Filer], int]:
    """Merge cached frames. Returns (filers by CIK, number of unit-error values dropped)."""
    rows: dict[int, list[tuple[str, str, float, int]]] = {}
    names: dict[int, str] = {}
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
            names[row["cik"]] = row["entityName"]  # paths sort by period: newest wins
            rows.setdefault(row["cik"], []).append((row["end"], row["accn"], val, year))
    filers: dict[int, Filer] = {}
    for cik, facts in rows.items():
        bad = _scale_errors([v for _, _, v, _ in facts], (assets or {}).get(cik))
        dropped += sum(v in bad for _, _, v, _ in facts)
        good = sorted(x for x in facts if x[2] not in bad)
        if not good:
            continue
        f = filers[cik] = Filer(cik, names[cik])
        for _, _, val, year in good:
            f.floats[year] = max(val, f.floats.get(year, 0.0))
        f.first_year, f.last_year = min(f.floats), max(f.floats)
        f.facts = [(end, accn, val) for end, accn, val, _ in good]
        f.accns = list(dict.fromkeys(a for _, a, _ in reversed(f.facts)))
    return filers, dropped


def prefilter(
    filers: dict[int, Filer], threshold: float = config.FLOAT_THRESHOLD
) -> list[Filer]:
    return [
        f for f in filers.values() if any(v >= threshold for v in f.floats.values())
    ]
