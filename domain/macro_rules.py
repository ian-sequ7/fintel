"""
Macro alarm rules ("rule C"): pure functions over dated series.

Core signals (each fires independently):
  - curve:  10y-3m spread positive now AND a qualifying inversion episode
            (>= N consecutive negative monthly averages) ended within the window.
  - credit: high-yield OAS above a threshold.
  - labor:  Sahm rule at or above a threshold.
Rule C fires when >= `core_signals_needed` core signals fire, OR the market
is more than `market_drawdown` below its 52-week high.

Early warnings (info only, never trades): credit OAS above warn level,
10-year yield above warn level.

Status: REVIEW if rule C fires; else INCOMPLETE if any input is missing or stale
(a clean OK can never be claimed on partial or old data); else WATCH if any core
signal or warning fires; else OK. A signal is stale when its latest observation is
older than its cadence limit (config [staleness]); stale inputs still count toward
REVIEW (conservative) but block OK/WATCH.
No network access here; callers pass in history and, for the staleness check, `today`.
"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

Series = list[tuple[datetime, float]]  # (date, value), oldest first

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "macro_rules.toml"


@dataclass
class Signal:
    key: str
    name: str
    value: float | None
    threshold: str
    fired: bool
    as_of: str | None
    note: str = ""


@dataclass
class MacroRulesResult:
    status: str  # OK | WATCH | REVIEW | INCOMPLETE
    rule_c_fired: bool
    core_fired: int
    core_needed: int
    signals: list[Signal] = field(default_factory=list)
    warnings: list[Signal] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    reason: str = ""
    stale: list[str] = field(default_factory=list)  # "SERIES as of YYYY-MM-DD"

    def to_dict(self) -> dict:
        return asdict(self)


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def _last(series: Series) -> tuple[datetime, float] | None:
    return series[-1] if series else None


def monthly_means(series: Series) -> list[tuple[str, float]]:
    """Calendar-month averages as ('YYYY-MM', mean), oldest first."""
    buckets: dict[str, list[float]] = {}
    for d, v in series:
        buckets.setdefault(d.strftime("%Y-%m"), []).append(v)
    return [(m, sum(vs) / len(vs)) for m, vs in sorted(buckets.items())]


def _months_between(a: str, b: str) -> int:
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (yb - ya) * 12 + (mb - ma)


def curve_signal(
    series: Series,
    min_inversion_months: int = 3,
    window_months: int = 24,
    min_depth: float = 0.0,
) -> Signal:
    """Re-steepening after a sustained inversion.

    An episode counts if it lasts >= min_inversion_months consecutive negative
    monthly means AND its deepest month is <= -min_depth (0 = any depth).
    """
    last = _last(series)
    if last is None:
        return Signal(
            "curve",
            "10y-3m curve re-steepening after inversion",
            None,
            "",
            False,
            None,
            "no data",
        )
    months = monthly_means(series)
    # Find the most recent inversion episode of sufficient length.
    episode_end = None
    run_start = None
    run_min = 0.0

    def _qualifies(start: int, end: int) -> bool:
        return end - start >= min_inversion_months and run_min <= -min_depth

    for i, (m, v) in enumerate(months):
        if v < 0:
            if run_start is None:
                run_start, run_min = i, v
            run_min = min(run_min, v)
        else:
            if run_start is not None and _qualifies(run_start, i):
                episode_end = months[i - 1][0]
            run_start = None
    if run_start is not None and _qualifies(run_start, len(months)):
        episode_end = months[-1][0]  # still inverted
    current_month = last[0].strftime("%Y-%m")
    positive_now = last[1] > 0
    since = _months_between(episode_end, current_month) if episode_end else None
    fired = bool(
        positive_now
        and episode_end
        and since is not None
        and 0 < since <= window_months
    )
    note = (
        f"last inversion (>= {min_inversion_months} mo) ended {episode_end}, {since} mo ago"
        if episode_end
        else f"no inversion of >= {min_inversion_months} months in history"
    )
    if min_depth > 0:
        note += f" (depth filter {min_depth:.2f} pending owner decision)"
        # Rule C as written has no depth filter: show that reading too when it differs.
        alt = curve_signal(series, min_inversion_months, window_months, 0.0)
        if alt.fired != fired:
            note += (
                f"; with no depth filter (rule as written) this signal would be "
                f"{'ON' if alt.fired else 'off'}: {alt.note}"
            )
    return Signal(
        "curve",
        "10y-3m curve re-steepening after inversion",
        round(last[1], 2),
        f"> 0 within {window_months} mo of a >= {min_inversion_months}-mo inversion",
        fired,
        last[0].date().isoformat(),
        note,
    )


def level_signal(
    key: str, name: str, series: Series, threshold: float, op: str
) -> Signal:
    last = _last(series)
    if last is None:
        return Signal(key, name, None, f"{op} {threshold}", False, None, "no data")
    v = last[1]
    fired = v > threshold if op == ">" else v >= threshold
    return Signal(
        key, name, round(v, 2), f"{op} {threshold}", fired, last[0].date().isoformat()
    )


def drawdown_signal(prices: Series, limit: float, ticker: str) -> Signal:
    """Latest close vs the max close of the trailing 52 weeks."""
    last = _last(prices)
    name = f"{ticker} more than {int(limit * 100)}% below 52-week high"
    if last is None:
        return Signal("market", name, None, f"<= -{limit:.0%}", False, None, "no data")
    cutoff = last[0].timestamp() - 365 * 86400
    window = [v for d, v in prices if d.timestamp() >= cutoff]
    dd = last[1] / max(window) - 1
    return Signal(
        "market",
        name,
        round(dd * 100, 1),
        f"<= -{limit * 100:.0f}%",
        dd <= -limit,
        last[0].date().isoformat(),
        "value is % from 52-week high",
    )


def stale_inputs(
    inputs: list[tuple[str, Series, str]], today: datetime, limits: dict
) -> list[str]:
    """'ID as of DATE' for each input whose latest observation is older than its cadence limit.

    inputs: (id, series, cadence) with cadence in daily|weekly|monthly; limits come from
    the [staleness] table (`<cadence>_max_days`). Empty series are 'missing', not stale.
    """
    out = []
    for sid, s, cadence in inputs:
        if s and (today.date() - s[-1][0].date()).days > limits[f"{cadence}_max_days"]:
            out.append(f"{sid} as of {s[-1][0].date().isoformat()}")
    return out


def evaluate(
    series: dict[str, Series],
    market_prices: Series,
    cfg: dict | None = None,
    today: datetime | None = None,
) -> MacroRulesResult:
    """Evaluate rule C and early warnings. `series` keys are FRED series ids.

    `today` enables the staleness check; None skips it (pure/offline callers).
    Production callers must pass it (orchestration/macro_alarm.py does).
    """
    cfg = cfg or load_config()
    rc, cu, cr, la, ra = (
        cfg["rule_c"],
        cfg["curve"],
        cfg["credit"],
        cfg["labor"],
        cfg["rates"],
    )
    missing = [
        s
        for s in (cu["series"], cr["series"], la["series"], ra["series"])
        if not series.get(s)
    ]
    core = [
        curve_signal(
            series.get(cu["series"], []),
            cu["min_inversion_months"],
            cu["resteepen_window_months"],
            cu.get("min_inversion_depth", 0.0),
        ),
        level_signal(
            "credit",
            "High-yield credit spread (OAS)",
            series.get(cr["series"], []),
            cr["fire_above"],
            ">",
        ),
        level_signal(
            "labor",
            "Sahm rule recession indicator",
            series.get(la["series"], []),
            la["fire_at_or_above"],
            ">=",
        ),
    ]
    market = drawdown_signal(market_prices, rc["market_drawdown"], rc["market_ticker"])
    if not market_prices:
        missing.append(rc["market_ticker"])
    warnings = [
        level_signal(
            "credit_warn",
            "High-yield spread early warning",
            series.get(cr["series"], []),
            cr["warn_above"],
            ">",
        ),
        level_signal(
            "rates_warn",
            "10-year Treasury early warning",
            series.get(ra["series"], []),
            ra["warn_above"],
            ">",
        ),
    ]
    stale = (
        stale_inputs(
            [
                (c["series"], series.get(c["series"], []), c["cadence"])
                for c in (cu, cr, la, ra)
            ]
            + [(rc["market_ticker"], market_prices, rc["market_cadence"])],
            today,
            cfg["staleness"],
        )
        if today is not None
        else []
    )
    core_fired = sum(s.fired for s in core)
    rule_c = core_fired >= rc["core_signals_needed"] or market.fired
    reason = ""
    if rule_c:
        status = "REVIEW"
    elif missing or stale:
        status = "INCOMPLETE"
        reason = "; ".join(
            ([f"Missing input(s): {', '.join(missing)}"] if missing else [])
            + [f"stale: {x}" for x in stale]
        )
    elif core_fired or any(w.fired for w in warnings):
        status = "WATCH"
    else:
        status = "OK"
    return MacroRulesResult(
        status,
        rule_c,
        core_fired,
        rc["core_signals_needed"],
        core + [market],
        warnings,
        missing,
        reason,
        stale,
    )
