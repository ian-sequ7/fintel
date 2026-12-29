"""
FRED macro context for the public report.

Fetches each tracked series once, evaluates rule C on the same data, and
returns per-indicator facts (value, 3-month change, 10-year percentile,
status). No severity/probability scores, no sector tags.
Never raises: on failure the alarm status is UNKNOWN with the error.
"""

from __future__ import annotations

import logging

from adapters.fred import MACRO_SERIES
from domain.macro_context import (
    change_3m,
    direction,
    fed_target,
    percentile_10y,
    span_years,
    status_for,
    yoy_series,
)
from domain.macro_rules import load_config
from orchestration.macro_alarm import _fetch_fred, build_macro_alarm

log = logging.getLogger(__name__)

# Index series shown as year-over-year % (date-aligned, blank months skipped).
YOY_SERIES = {"CPIAUCSL", "CPILFESL", "PCEPI"}
# Level series whose 3-month change is more meaningful as a % change.
PCT_CHANGE_SERIES = {
    "PAYEMS", "GDP", "INDPRO", "RSXFS", "CSUSHPINSA", "WILL5000PR",
    "GOLDAMGBD228NLBM", "DCOILWTICO", "DCOILBRENTEU", "DTWEXBGS", "WALCL",
    "BOGZ1FL073164003Q", "HOUST", "ICSA",
}  # fmt: skip
# Shown through the synthetic "Fed target range" row instead.
_FED_TARGET = ("DFEDTARU", "DFEDTARL")
FRED_URL = "https://fred.stlouisfed.org/series/{}"


def _row(sid: str, series: list, alarm: dict) -> dict | None:
    name, unit = MACRO_SERIES[sid]
    if sid in YOY_SERIES:
        series, unit = yoy_series(series), "% YoY"
    if not series:
        return None
    ch = change_3m(series)
    pct = change_3m(series, pct=True) if sid in PCT_CHANGE_SERIES else None
    status, note = status_for(sid, alarm)
    return {
        "id": sid,
        "name": name,
        "unit": unit,
        "value": round(series[-1][1], 2),
        "date": series[-1][0].date().isoformat(),
        "change3m": None if ch is None else round(ch, 2),
        "change3mPct": None if pct is None else round(pct, 1),
        "direction": direction(series, ch),
        "percentile10y": percentile_10y(series),
        "percentileYears": span_years(series),
        "status": status,
        "note": note,
        "source": "FRED",
        "sourceUrl": FRED_URL.format(sid),
    }


def build_context(histories: dict, alarm: dict) -> list[dict]:
    """Per-indicator facts from raw histories and the rule C result."""
    rows = []
    for sid in MACRO_SERIES:
        if sid in _FED_TARGET or not histories.get(sid):
            continue
        row = _row(sid, histories[sid], alarm)
        if row:
            rows.append(row)
    if all(histories.get(s) for s in _FED_TARGET):
        ft = fed_target(histories["DFEDTARU"], histories["DFEDTARL"])
        rows.append(
            {
                "id": "FEDTARGET",
                "name": "Fed target range",
                "unit": "%",
                "value": ft["value"],
                "display": ft["display"],
                "date": ft["date"],
                "change3m": ft["change3m"],
                "change3mPct": None,
                "direction": ft["direction"],
                "percentile10y": ft["percentile10y"],
                "percentileYears": span_years(histories["DFEDTARU"]),
                "status": "context",
                "note": ft["note"],
                "lastMove": ft["lastMove"],
                "source": "FRED",
                "sourceUrl": FRED_URL.format("DFEDTARU"),
            }
        )
    by_id = {r["id"]: r for r in rows}
    cpi, core = by_id.get("CPIAUCSL"), by_id.get("CPILFESL")
    if cpi and core:
        gap = cpi["value"] - core["value"]
        cpi["note"] = (cpi["note"] + " " if cpi["note"] else "") + (
            f"Headline {cpi['value']:.2f}% vs core {core['value']:.2f}% YoY "
            f"(gap {gap:+.2f}pt)."
        )
    return rows


def fetch_macro() -> tuple[list[dict], dict]:
    """Return (indicator rows, rule C alarm dict). Never raises."""
    try:
        cfg = load_config()
        ids = sorted(set(MACRO_SERIES) | {cfg[k]["series"] for k in ("curve", "credit", "labor", "rates")})
        histories, errors = _fetch_fred(ids)
        alarm = build_macro_alarm(histories, errors)
        return build_context(histories, alarm), alarm
    except Exception as e:
        log.warning("macro fetch failed: %s", e)
        return [], build_macro_alarm({}, [str(e)])
