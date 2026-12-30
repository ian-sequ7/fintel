"""Tests for domain.macro_rules (rule C macro alarm). Synthetic fixture series only."""

from datetime import datetime, timedelta

from domain.macro_rules import (
    curve_signal,
    drawdown_signal,
    evaluate,
    load_config,
    monthly_means,
)


def monthly(values, start=(2020, 1)):
    y, m = start
    out = []
    for v in values:
        out.append((datetime(y, m, 15), v))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def daily_prices(values, end=datetime(2026, 12, 18)):
    n = len(values)
    return [(end - timedelta(days=n - 1 - i), v) for i, v in enumerate(values)]


CFG = load_config()


def test_monthly_means_groups_by_calendar_month():
    s = [
        (datetime(2026, 1, 2), 1.0),
        (datetime(2026, 1, 30), 3.0),
        (datetime(2026, 2, 1), 5.0),
    ]
    assert monthly_means(s) == [("2026-01", 2.0), ("2026-02", 5.0)]


def test_curve_fires_after_long_inversion_recently_ended():
    s = monthly([0.5] * 6 + [-0.4] * 6 + [0.3] * 5)  # inversion ended 5 months ago
    sig = curve_signal(s, 3, 24)
    assert sig.fired


def test_curve_ignores_short_inversion():
    s = monthly([0.5] * 6 + [-0.4] * 2 + [0.3] * 5)  # only 2 months inverted
    assert not curve_signal(s, 3, 24).fired


def test_curve_does_not_fire_when_inversion_is_old():
    s = monthly([-0.4] * 6 + [0.3] * 30)  # ended 30 months ago
    assert not curve_signal(s, 3, 24).fired


def test_curve_does_not_fire_while_still_inverted():
    s = monthly([0.5] * 3 + [-0.4] * 6)
    assert not curve_signal(s, 3, 24).fired


def test_drawdown_uses_trailing_52_weeks():
    prices = daily_prices([100.0] * 200 + [79.0])  # 21% below the high
    assert drawdown_signal(prices, 0.20, "VTI").fired
    prices = daily_prices([100.0] * 200 + [85.0])
    assert not drawdown_signal(prices, 0.20, "VTI").fired


def _base(curve=0.5, oas=3.6, sahm=-0.03, dgs10=4.9):
    return {
        "T10Y3M": monthly([curve] * 12),
        "BAMLH0A0HYM2": monthly([oas] * 12),
        "SAHMREALTIME": monthly([sahm] * 12),
        "DGS10": monthly([dgs10] * 12),
    }


def test_status_ok_when_nothing_fires():
    r = evaluate(_base(), daily_prices([100.0] * 300), CFG)
    assert r.status == "OK" and not r.rule_c_fired and r.core_fired == 0


def test_one_core_signal_is_watch_not_review():
    r = evaluate(_base(oas=6.5), daily_prices([100.0] * 300), CFG)
    assert r.status == "WATCH" and r.core_fired == 1 and not r.rule_c_fired


def test_two_core_signals_trigger_review():
    r = evaluate(_base(oas=6.5, sahm=0.6), daily_prices([100.0] * 300), CFG)
    assert r.status == "REVIEW" and r.rule_c_fired


def test_market_drawdown_alone_triggers_review():
    r = evaluate(_base(), daily_prices([100.0] * 300 + [75.0]), CFG)
    assert r.rule_c_fired and r.status == "REVIEW"


def test_early_warnings_set_watch_only():
    r = evaluate(_base(oas=5.2, dgs10=5.6), daily_prices([100.0] * 300), CFG)
    assert r.status == "WATCH" and not r.rule_c_fired
    assert {w.key for w in r.warnings if w.fired} == {"credit_warn", "rates_warn"}


def test_missing_series_reported_not_guessed():
    s = _base()
    del s["SAHMREALTIME"]
    r = evaluate(s, [], CFG)
    assert "SAHMREALTIME" in r.missing and "VTI" in r.missing
    labor = next(x for x in r.signals if x.key == "labor")
    assert labor.value is None and not labor.fired


def test_curve_min_depth_ignores_shallow_inversion():
    s = monthly([0.5] * 6 + [-0.03] * 4 + [0.3] * 5)  # shallow, recent
    assert curve_signal(s, 3, 24, 0.0).fired
    assert not curve_signal(s, 3, 24, 0.25).fired
    deep = monthly([0.5] * 6 + [-0.03, -0.6, -0.1] + [0.3] * 5)
    assert curve_signal(deep, 3, 24, 0.25).fired


def test_curve_shows_the_no_depth_reading_when_it_differs():
    # truth-6: a shallow 3-month inversion (Jun-Aug 2025, -0.02..-0.04) fires under the rule as
    # written (no depth) but not with the pending 0.25 filter; both readings must be visible.
    from datetime import datetime

    from domain.macro_rules import curve_signal

    series = []
    for y, m, v in [(2025, 4, 0.3), (2025, 5, 0.2), (2025, 6, -0.04), (2025, 7, -0.02), (2025, 8, -0.04),
                    (2025, 9, 0.1), (2026, 6, 0.3), (2026, 12, 0.54)]:
        series.append((datetime(y, m, 15), v))
    sig = curve_signal(series, 3, 24, 0.25)
    assert sig.fired is False
    assert "pending owner decision" in sig.note and "would be ON" in sig.note and "2025-08" in sig.note
    assert curve_signal(series, 3, 24, 0.0).fired is True
