"""
"Is the growth real?" flags for the policy screen. Pure functions.

CONTEXT ONLY: ACQUIRED (growth likely bought) and CYCLICAL-PEAK (growth likely a cycle spike)
are shown next to a row and never enter a verdict, reason or rank. A flag is FLAG when any leg
fires, CLEAR when every leg could be evaluated and none fired, else UNKNOWN.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from adapters.sec_facts import GrowthInputs

SOURCE = "SEC XBRL"
FLAG, CLEAR, UNKNOWN = "FLAG", "CLEAR", "UNKNOWN"


def _money(v: float) -> str:
    for size, unit in ((1e9, "B"), (1e6, "M")):
        if abs(v) >= size:
            return f"${v / size:.1f}{unit}"
    return f"${v:,.0f}"


def _growth(now: float | None, prior: float | None) -> float | None:
    return None if now is None or not prior or prior <= 0 else now / prior - 1


def _result(legs: list[tuple[str, bool | None, str, str | None]]) -> dict:
    """legs: (name, fired or None when not evaluable, detail, as-of date)."""
    fired = [{"leg": n, "detail": d, "asOf": a} for n, hit, d, a in legs if hit]
    if fired:
        return {"status": FLAG, "legs": fired}
    return {"status": UNKNOWN if any(hit is None for _, hit, _, _ in legs) else CLEAR}


def _goodwill_leg(g: GrowthInputs, cfg: dict):
    now, prior = g.goodwill, g.goodwill_prior
    hit, detail = None, ""
    if now is not None and prior is not None:
        growth = _growth(now, prior)
        # From zero, any goodwill is an increase beyond every percentage.
        hit = now > 0 if prior == 0 else growth is not None and growth > cfg["goodwill_growth"]
        change = f"{growth:+.0%}" if growth is not None else "new"
        detail = f"goodwill {change}: {_money(prior)} ({g.prior_end}) to {_money(now)}"
    return "goodwill", hit, detail, g.quarter_end


def _assets_leg(g: GrowthInputs, cfg: dict):
    assets = _growth(g.assets, g.assets_prior)
    revenue = _growth(g.revenue_q, g.revenue_q_prior_year)
    hit, detail = None, ""
    if assets is not None and assets <= cfg["assets_growth"]:
        hit = False
    elif assets is not None and revenue is not None:
        hit = revenue >= cfg["assets_min_revenue_growth"]
        detail = (
            f"total assets {assets:+.0%}: {_money(g.assets_prior)} ({g.prior_end}) to "
            f"{_money(g.assets)}, with revenue {revenue:+.0%}"
        )
    return "assets", hit, detail, g.quarter_end


def _acquisitions_leg(g: GrowthInputs, cfg: dict):
    base = g.revenue_ttm_prior
    hit, detail = None, ""
    if base and base > 0:
        limit = cfg["acquisitions_to_revenue"] * base
        paid, label = g.acquisitions_ttm, "paid"
        if paid is None and g.acquisitions_floor is not None and g.acquisitions_floor > limit:
            paid, label = g.acquisitions_floor, "at least paid"
        if paid is not None:
            hit = paid > limit
            detail = (
                f"{label} {_money(paid)} for businesses in the 12 months to {g.quarter_end}, "
                f"{paid / base:.0%} of the prior year's revenue {_money(base)}"
            )
    return "acquisitions", hit, detail, g.quarter_end


def _margin_leg(g: GrowthInputs, cfg: dict):
    hit, detail = None, ""
    if g.opm_ttm is not None and g.opm_prior_max is not None and g.opm_prior_years >= cfg["margin_min_prior_years"]:
        gap = (g.opm_ttm - g.opm_prior_max) * 100
        hit = gap > cfg["margin_above_prior_max_pts"]
        detail = (
            f"trailing operating margin {g.opm_ttm:.1%} vs best of {g.opm_prior_years} prior fiscal years "
            f"{g.opm_prior_max:.1%} (year ended {g.opm_prior_max_year}): {gap:+.1f} points"
        )
    return "margin", hit, detail, g.quarter_end


def _surge_leg(g: GrowthInputs, industry: str | None, cfg: dict):
    revenue = _growth(g.revenue_q, g.revenue_q_prior_year)
    hit, detail = None, ""
    if revenue is not None and revenue < cfg["surge_revenue_growth"]:
        hit = False
    elif revenue is not None and industry:
        hit = any(name.lower() in industry.lower() for name in cfg["cyclical_industries"])
        detail = f"revenue {revenue:+.0%} y/y in a cyclical industry"
    return "revenue surge", hit, detail, g.quarter_end


def growth_flags(g: GrowthInputs, industry: str | None, cfg: dict) -> dict:
    """`industry` only selects whether the surge leg applies; it is never part of the output.
    `cfg` is the [context_flags] table."""
    return {
        "source": SOURCE,
        "asOf": g.quarter_end,
        "acquired": _result([leg(g, cfg) for leg in (_goodwill_leg, _assets_leg, _acquisitions_leg)]),
        "cyclicalPeak": _result([_margin_leg(g, cfg), _surge_leg(g, industry, cfg)]),
    }
