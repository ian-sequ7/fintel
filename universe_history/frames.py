"""SEC frames dei/EntityPublicFloat: parsing and the large-company pre-filter."""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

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
    rescaled: list[tuple[str, float]] = field(
        default_factory=list
    )  # (end, value as filed)
    later_checked: int = 0  # unit checks that had to look at later years
    filed_dates: list[str | None] = field(
        default_factory=list
    )  # of the facts, set by build
    facts: list[tuple[str, str, float]] = field(
        default_factory=list
    )  # (end, accn, float)


Assets = list[tuple[str, float]]  # (balance sheet date, total assets)


def load_assets(assets_dir: Path) -> dict[int, Assets]:
    out: dict[int, Assets] = {}
    for path in sorted(assets_dir.glob("CY*.json")):
        for row in json.loads(path.read_text())["data"]:
            out.setdefault(row["cik"], []).append((row["end"], float(row["val"])))
    return out


def _assets_near(assets: Assets, end: str) -> float | None:
    """Largest total assets reported around the float date (any date if none is near)."""
    day = dt.date.fromisoformat(end)
    near = [
        v
        for d, v in assets
        if abs((dt.date.fromisoformat(d) - day).days) <= config.ASSET_WINDOW_DAYS
    ]
    return max(near or [v for _, v in assets], default=0.0) or None


def _check(value: float, prior: list[float], later: list[float], assets: float | None):
    """(is a unit error, neighbour reference, whether later years were needed)."""
    too_big = value > config.FLOAT_MAX
    if prior and value <= config.CONTINUITY * max(prior[-3:]) and not too_big:
        return False, None, False
    if assets is None:  # only the other years to go on
        others = prior + later
        ref = median(others) if others else None
        far = ref is not None and value > config.NEIGHBOUR_MULTIPLE * ref
        return far or too_big, ref, bool(later)
    # recent prior years: a long history would lag a filer that has since grown
    ref = median(prior[-3:] or later) if prior or later else None
    far = ref is not None and value > config.NEIGHBOUR_MULTIPLE * ref
    by_size = too_big or value > config.ANY_ASSET_MULTIPLE * assets
    error = by_size or (far and value > config.NEIGHBOUR_ASSET_MULTIPLE * assets)
    if not prior and ref is not None and ref > config.ANY_ASSET_MULTIPLE * assets:
        ref = None  # the later years are themselves wrong
    # counted when later years alone made it an error
    return error, ref, error and not prior and not by_size


def _rescaled(value: float, ref: float | None, assets: float | None) -> float | None:
    """value / 1,000 or / 1,000,000 if that fits the neighbours and balance sheet, else None."""
    if ref is None and assets is None:
        return None
    for factor in config.SCALE_FACTORS:
        small = value / factor
        if not config.FLOAT_LISTED_MIN <= small <= config.FLOAT_MAX:
            continue
        if assets is not None and small > config.ANY_ASSET_MULTIPLE * assets:
            continue
        if (
            ref is None
            or ref / config.RESCALE_BAND <= small <= ref * config.RESCALE_BAND
        ):
            return small
    return None


def load_filers(
    frames_dir: Path, assets: dict[int, Assets] | None = None
) -> tuple[dict[int, Filer], int]:
    """Merge cached frames and repair unit errors, oldest year first.

    Returns (filers by CIK, number of values dropped as unit errors).
    """
    rows: dict[int, list[tuple[str, str, float, int]]] = {}
    names: dict[int, str] = {}
    for path in sorted(frames_dir.glob("CY*.json")):
        m = _PERIOD.fullmatch(path.stem)
        if not m:
            continue
        year = int(m.group(1))
        for row in json.loads(path.read_text())["data"]:
            val = float(row["val"])
            if val < config.FLOAT_LISTED_MIN:
                continue
            names[row["cik"]] = row["entityName"]  # paths sort by period: newest wins
            rows.setdefault(row["cik"], []).append((row["end"], row["accn"], val, year))
    filers: dict[int, Filer] = {}
    dropped = 0
    for cik, facts in rows.items():
        facts.sort()
        f = Filer(cik, names[cik])
        sheets = (assets or {}).get(cik, [])
        for i, (end, accn, val, year) in enumerate(facts):
            size = _assets_near(sheets, end)
            prior = [v for _, _, v in f.facts]
            error, ref, later = _check(val, prior, [x[2] for x in facts[i + 1 :]], size)
            f.later_checked += later
            if error:
                small = _rescaled(val, ref, size)
                if small is None:
                    dropped += 1
                    continue
                f.rescaled.append((end, val))
                val = small
            f.facts.append((end, accn, val))
            f.floats[year] = max(val, f.floats.get(year, 0.0))
        if not f.facts:
            continue
        f.first_year, f.last_year = min(f.floats), max(f.floats)
        f.accns = list(dict.fromkeys(a for _, a, _ in reversed(f.facts)))
        filers[cik] = f
    return filers, dropped


def prefilter(
    filers: dict[int, Filer], threshold: float = config.FLOAT_THRESHOLD
) -> list[Filer]:
    return [
        f for f in filers.values() if any(v >= threshold for v in f.floats.values())
    ]
