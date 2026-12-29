"""
Macro context: facts about each FRED series, derived from its own history.

Pure functions over dated series (oldest first). Nothing here is a forecast or
a score. Per series we report the latest value, its 3-month change, where it
sits in its own 10-year range, and a status:

  alarm   a rule C core signal is ON for this series (thresholds: config/macro_rules.toml)
  watch   a rule C early warning is ON for this series
  context everything else (no threshold is claimed)

Dates are aligned by calendar, never by list position, because FRED has blank
months (e.g. CPI for 2025-10).
"""

from __future__ import annotations

from datetime import datetime, timedelta

Series = list[tuple[datetime, float]]

FLAT_BAND = 0.02  # |3m change| below 2% of the 10-year range is shown as flat
MAX_GAP_DAYS = 40  # reference observation must be this close to the 3-month mark
MIN_PERCENTILE_POINTS = 24


def _shift_months(d: datetime, months: int) -> datetime:
    total = d.year * 12 + (d.month - 1) + months
    y, m = divmod(total, 12)
    day = min(d.day, 28)
    return d.replace(year=y, month=m + 1, day=day)


def value_on_or_before(series: Series, target: datetime) -> tuple[datetime, float] | None:
    """Latest observation dated <= target."""
    best = None
    for d, v in series:
        if d <= target:
            best = (d, v)
        else:
            break
    return best


def yoy_series(series: Series) -> Series:
    """Year-over-year % change, matched on calendar month (monthly index series).

    A month whose year-ago value is missing is skipped, not misaligned.
    """
    by_month = {(d.year, d.month): v for d, v in series}
    out: Series = []
    for d, v in series:
        base = by_month.get((d.year - 1, d.month))
        if base:
            out.append((d, (v / base - 1) * 100))
    return out


def change_3m(series: Series, pct: bool = False) -> float | None:
    """Latest value minus the value 3 calendar months earlier (or % change)."""
    if not series:
        return None
    d, v = series[-1]
    target = _shift_months(d, -3)
    ref = value_on_or_before(series, target)
    if ref is None or (target - ref[0]).days > MAX_GAP_DAYS:
        return None
    if pct:
        return None if ref[1] == 0 else (v / ref[1] - 1) * 100
    return v - ref[1]


def percentile_10y(series: Series) -> int | None:
    """Share (0-100) of the last 10 years' observations at or below the latest."""
    if not series:
        return None
    d, v = series[-1]
    window = [x for dd, x in series if dd >= _shift_months(d, -120)]
    if len(window) < MIN_PERCENTILE_POINTS:
        return None
    return round(100 * sum(1 for x in window if x <= v) / len(window))


def direction(series: Series, change: float | None) -> str:
    """'up' | 'down' | 'flat' | 'none' from the 3-month change (in the series' own units)."""
    if change is None:
        return "none"
    d, _ = series[-1]
    window = [x for dd, x in series if dd >= _shift_months(d, -120)]
    span = (max(window) - min(window)) if window else 0
    if abs(change) <= FLAT_BAND * span:
        return "flat"
    return "up" if change > 0 else "down"


def last_move(series: Series) -> tuple[datetime, float, float] | None:
    """Most recent change in a step series: (date, old, new). None if never changed."""
    for i in range(len(series) - 1, 0, -1):
        if series[i][1] != series[i - 1][1]:
            return series[i][0], series[i - 1][1], series[i][1]
    return None


def _range_move(upper: Series, lower: Series) -> tuple[datetime, float, float] | None:
    """Latest date either bound changed; (date, old, new) of the bound that moved
    (upper if both did), so a lower-only move after an upper move is not missed."""
    mu, ml = last_move(upper), last_move(lower)
    moves = [m for m in (mu, ml) if m]
    if not moves:
        return None
    d = max(m[0] for m in moves)
    return mu if mu and mu[0] == d else ml


def fed_target(upper: Series, lower: Series) -> dict | None:
    """Fed target range from DFEDTARU/DFEDTARL, with its last move."""
    if not upper or not lower:
        return None
    hi, lo = upper[-1][1], lower[-1][1]
    mv = _range_move(upper, lower)
    if mv is None:
        note = "No change in the target range in the available history"
    else:
        d, old, new = mv
        verb = "raised" if new > old else "cut"
        note = f"Fed {verb} the target range {abs(new - old):.2f}pt on {d.date().isoformat()}"
    ch = change_3m(upper)
    return {
        "value": hi,
        "display": f"{lo:.2f}–{hi:.2f}",
        "date": upper[-1][0].date().isoformat(),
        "change3m": ch,
        "direction": direction(upper, ch),
        "percentile10y": percentile_10y(upper),
        "note": note,
        "lastMove": (
            None
            if mv is None
            else {"date": mv[0].date().isoformat(), "from": mv[1], "to": mv[2]}
        ),
    }


# series_id -> rule C signal keys that make it "alarm" / "watch" (from MacroRulesResult)
_ALARM_KEYS = {"T10Y3M": "curve", "BAMLH0A0HYM2": "credit", "SAHMREALTIME": "labor"}
_WATCH_KEYS = {"BAMLH0A0HYM2": "credit_warn", "DGS10": "rates_warn"}


def status_for(series_id: str, alarm: dict) -> tuple[str, str]:
    """(status, note) for a series from the rule C result dict. Thresholds live in the config."""
    sigs = {s["key"]: s for s in alarm.get("signals", []) + alarm.get("warnings", [])}
    key = _ALARM_KEYS.get(series_id)
    if key and sigs.get(key, {}).get("fired"):
        return "alarm", f"Rule C signal ON ({sigs[key]['threshold']})"
    key = _WATCH_KEYS.get(series_id)
    if key and sigs.get(key, {}).get("fired"):
        return "watch", f"Early warning ON ({sigs[key]['threshold']})"
    return "context", ""


def span_years(series: Series) -> float:
    """Years of history used for the percentile (at most 10)."""
    if not series:
        return 0.0
    d = series[-1][0]
    first = next(dd for dd, _ in series if dd >= _shift_months(d, -120))
    return round((d - first).days / 365.25, 1)
