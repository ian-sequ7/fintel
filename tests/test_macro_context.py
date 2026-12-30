"""Macro context: date-aligned trend/percentile/YoY, Fed move, classification, rule C INCOMPLETE."""

from datetime import datetime, timedelta

from domain.macro_context import (
    change_3m,
    direction,
    fed_target,
    last_move,
    percentile_10y,
    status_for,
    yoy_series,
)
from domain.macro_rules import evaluate, load_config
from orchestration.macro_fetch import build_context


def monthly(values, start=(2024, 1), skip=()):
    y, m = start
    out = []
    for i, v in enumerate(values):
        if i not in skip:
            out.append((datetime(y, m, 1), v))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def test_yoy_aligns_by_date_not_index_when_a_month_is_blank():
    # 2025-10 missing: index offset 12 would pair 2026-11 with 2025-12 (wrong).
    vals = [100 + i for i in range(24)]  # 2024-01 .. 2025-12
    s = monthly(vals, start=(2024, 1))
    s = [(d, v) for d, v in s if d != datetime(2024, 10, 1)]  # gap in base year
    out = dict(yoy_series(s))
    assert datetime(2025, 10, 1) not in out  # base month blank -> skipped, not misaligned
    assert round(out[datetime(2025, 11, 1)], 4) == round((122 / 110 - 1) * 100, 4)


def test_change_3m_uses_calendar_months_across_gap():
    s = monthly([1, 2, 3, 4, 5, 6], skip=(2,))  # Mar missing
    # latest Jun; 3m back = Mar (blank) -> falls back to Feb (value 2), within gap limit
    assert change_3m(s) == 6 - 2


def test_change_3m_none_when_reference_too_old():
    s = [(datetime(2020, 1, 1), 1.0), (datetime(2026, 6, 1), 2.0)]
    assert change_3m(s) is None


def test_percentile_10y_and_short_history():
    s = monthly(list(range(1, 61)))  # 60 points, latest is max
    assert percentile_10y(s) == 100
    s2 = monthly([5] * 10)
    assert percentile_10y(s2) is None  # too short to claim a percentile
    s3 = monthly(list(range(60, 0, -1)))
    assert percentile_10y(s3) == round(100 / 60)


def test_direction_flat_band():
    s = monthly([0, 100] + [50] * 30)
    assert direction(s, 0.5) == "flat"
    assert direction(s, 10) == "up" and direction(s, -10) == "down"
    assert direction(s, None) == "none"


def test_fed_move_detection_from_target_range():
    days = [datetime(2026, 11, 1) + timedelta(days=i) for i in range(60)]
    up = [(d, 3.75 if d < datetime(2026, 12, 10) else 4.00) for d in days]
    lo = [(d, v - 0.25) for d, v in up]
    assert last_move(up) == (datetime(2026, 12, 10), 3.75, 4.00)
    ft = fed_target(up, lo)
    assert ft["display"] == "3.75–4.00"
    assert ft["note"] == "Fed raised the target range 0.25pt on 2026-12-10"
    assert fed_target([(days[0], 4.0)], [(days[0], 3.75)])["lastMove"] is None


def test_status_comes_from_rule_c_signals_only():
    alarm = {
        "signals": [{"key": "credit", "fired": True, "threshold": "> 6.0"}],
        "warnings": [{"key": "rates_warn", "fired": True, "threshold": "> 5.5"}],
    }
    assert status_for("BAMLH0A0HYM2", alarm)[0] == "alarm"
    assert status_for("DGS10", alarm)[0] == "watch"
    assert status_for("DTWEXBGS", alarm)[0] == "context"


def test_build_context_rows_have_no_scores_or_sectors():
    cpi = monthly([100 + i * 0.3 for i in range(40)], start=(2023, 1))
    core = monthly([100 + i * 0.2 for i in range(40)], start=(2023, 1))
    rows = build_context({"CPIAUCSL": cpi, "CPILFESL": core}, {"signals": [], "warnings": []})
    cpi_row = next(r for r in rows if r["id"] == "CPIAUCSL")
    assert cpi_row["unit"] == "% YoY" and "vs core" in cpi_row["note"]
    for r in rows:
        assert not {"severity", "likelihood", "affectedSectors"} & set(r)
        assert r["status"] in {"alarm", "watch", "context"}


def test_rule_c_incomplete_when_input_missing_never_ok():
    cfg = load_config()
    ok = [(datetime(2026, 12, 1) - timedelta(days=30 * i), 1.0) for i in range(30)][::-1]
    series = {cfg[k]["series"]: ok for k in ("curve", "credit", "labor", "rates")}
    prices = [(datetime(2026, 12, 1) - timedelta(days=i), 100.0) for i in range(400)][::-1]
    assert evaluate(series, prices, cfg).status != "INCOMPLETE"
    no_prices = evaluate(series, [], cfg)
    assert no_prices.status == "INCOMPLETE" and "VTI" in no_prices.reason
    no_labor = {k: v for k, v in series.items() if k != cfg["labor"]["series"]}
    r = evaluate(no_labor, prices, cfg)
    assert r.status == "INCOMPLETE" and cfg["labor"]["series"] in r.missing
