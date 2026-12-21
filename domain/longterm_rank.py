"""
Long-term ownership rank (pure scoring; no network).

Criteria and weights were fixed on 2026-12-21, BEFORE the reference run, and must
not be tuned to change an outcome:
  Quality 40:    ROIC proxy 15, operating margin avg 10, FCF/net income 10, FCF margin avg 5
  Durability 30: revenue-decline years 10 (fewer better), worst operating margin 10,
                 worst 10y drawdown 10 (less negative better)
  Growth 10:     5y revenue CAGR 10
  Valuation 15:  FCF yield 10, forward P/E 5 (lower better)
  Shareholder 5: 4y change in diluted shares 5 (lower better)
Score = sum of weight x percentile rank within the set (0-100). Missing metric = 0.5 (neutral).
The rank is relative to the set it is given, so it is only meaningful within that set.
"""

from __future__ import annotations

import math

# metric -> (weight, direction); direction -1 means lower is better
WEIGHTS: dict[str, tuple[float, int]] = {
    "roic_proxy_%": (15, 1),
    "opm_avg_%": (10, 1),
    "fcf_conversion": (10, 1),
    "fcf_margin_avg_%": (5, 1),
    "rev_decline_yrs": (10, -1),
    "opm_min_%": (10, 1),
    "maxdd_10y_%": (10, 1),
    "rev_cagr_5y_%": (10, 1),
    "fcf_yield_%": (10, 1),
    "fwd_pe": (5, -1),
    "shares_chg_4y_%": (5, -1),
}
NEUTRAL = 0.5


def _valid(v: object) -> bool:
    return isinstance(v, (int, float)) and not math.isnan(v)


def percentile_ranks(values: list[float | None]) -> list[float | None]:
    """Average-rank percentile among the non-missing values (pandas rank(pct=True)):
    ties share the mean rank, divided by the count of non-missing values."""
    idx = [i for i, v in enumerate(values) if _valid(v)]
    n = len(idx)
    out: list[float | None] = [None] * len(values)
    for i in idx:
        below = sum(1 for j in idx if values[j] < values[i])  # type: ignore[operator]
        equal = sum(1 for j in idx if values[j] == values[i])
        out[i] = (below + (equal + 1) / 2) / n
    return out


def score_set(metrics: dict[str, dict]) -> dict[str, float]:
    """ticker -> score (0-100, 1 decimal). `metrics`: ticker -> {metric name: value or None}."""
    tickers = list(metrics)
    total = dict.fromkeys(tickers, 0.0)
    for name, (weight, sign) in WEIGHTS.items():
        col = [metrics[t].get(name) for t in tickers]
        pct = percentile_ranks([v * sign if _valid(v) else None for v in col])  # type: ignore[operator]
        for t, p in zip(tickers, pct):
            total[t] += weight * (NEUTRAL if p is None else p)
    return {t: round(s, 1) for t, s in total.items()}


def rank_order(scores: dict[str, float]) -> dict[str, int]:
    """ticker -> rank, 1 = best; equal scores share a rank."""
    return {t: 1 + sum(1 for s in scores.values() if s > scores[t]) for t in scores}
