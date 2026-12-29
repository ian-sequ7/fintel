"""Rule C staleness (max-age) and Fed range move detection."""

from datetime import datetime, timedelta

from domain.macro_context import fed_target
from domain.macro_rules import evaluate, load_config

TODAY = datetime(2026, 12, 29)
CFG = load_config()


def _s(last, n=60, step=1):
    return [(last - timedelta(days=step * i), 1.0) for i in range(n)][::-1]


def _inputs(**last):
    d = {
        CFG["curve"]["series"]: _s(TODAY),
        CFG["credit"]["series"]: _s(TODAY),
        CFG["labor"]["series"]: _s(datetime(2026, 11, 1), step=30),
        CFG["rates"]["series"]: _s(TODAY),
    }
    d.update(last)
    return d, _s(TODAY, 400)


def test_fresh_inputs_not_stale():
    s, p = _inputs()
    r = evaluate(s, p, CFG, today=TODAY)
    assert r.stale == [] and r.status != "INCOMPLETE"


def test_daily_stale_after_10_days_is_incomplete_with_reason():
    sid = CFG["credit"]["series"]
    s, p = _inputs(**{sid: _s(TODAY - timedelta(days=11))})
    r = evaluate(s, p, CFG, today=TODAY)
    assert r.status == "INCOMPLETE"
    assert r.reason == f"stale: {sid} as of {(TODAY - timedelta(days=11)).date()}"
    s, p = _inputs(**{sid: _s(TODAY - timedelta(days=10))})
    assert evaluate(s, p, CFG, today=TODAY).stale == []


def test_monthly_limit_is_75_days():
    sid = CFG["labor"]["series"]
    ok, p = _inputs(**{sid: _s(TODAY - timedelta(days=75), step=30)})
    assert evaluate(ok, p, CFG, today=TODAY).stale == []
    old, p = _inputs(**{sid: _s(TODAY - timedelta(days=76), step=30)})
    assert evaluate(old, p, CFG, today=TODAY).status == "INCOMPLETE"


def test_stale_prices_and_config_limit():
    s, _ = _inputs()
    old_prices = _s(TODAY - timedelta(days=30), 400)
    r = evaluate(s, old_prices, CFG, today=TODAY)
    assert r.status == "INCOMPLETE" and r.stale[0].startswith("VTI as of")
    loose = {**CFG, "staleness": {**CFG["staleness"], "daily_max_days": 60}}
    assert evaluate(s, old_prices, loose, today=TODAY).stale == []


def test_no_today_skips_check():
    s, p = _inputs(**{CFG["credit"]["series"]: _s(datetime(2020, 1, 1))})
    assert evaluate(s, p, CFG).stale == []


def test_fed_note_when_both_bounds_move_and_lower_only_move():
    days = [datetime(2026, 11, 1) + timedelta(days=i) for i in range(60)]
    up = [(d, 4.0) for d in days]
    lo = [(d, 3.75 if d < datetime(2026, 12, 10) else 3.5) for d in days]
    assert "cut the target range 0.25pt on 2026-12-10" in fed_target(up, lo)["note"]
    up2 = [(d, 4.0 if d < datetime(2026, 12, 10) else 3.75) for d in days]
    lo2 = [(d, v - 0.25) for d, v in up2]
    assert "cut the target range 0.25pt on 2026-12-10" in fed_target(up2, lo2)["note"]
