"""
Overfitting diagnostics.

PBO: Bailey, Borwein, Lopez de Prado and Zhu (2017), "The probability of backtest overfitting",
Journal of Computational Finance 20(4), via combinatorially symmetric cross-validation (CSCV).
Deflated Sharpe ratio: Bailey and Lopez de Prado (2014), Journal of Portfolio Management 40(5).
"""

from __future__ import annotations

import math
from itertools import combinations
from statistics import NormalDist

import numpy as np

EULER_GAMMA = 0.5772156649015329
_NORMAL = NormalDist()


def pbo(
    returns: np.ndarray, splits: int = 16, metric: str = "sharpe", eligible: np.ndarray | None = None
) -> tuple[float, np.ndarray]:
    """(PBO, logits). `returns` is periods x configurations. The periods are cut into `splits`
    contiguous blocks; for every choice of half of them the best in-sample configuration is ranked
    on the other half. PBO is the share of choices in which it lands at or below the median.
    `metric` is "sharpe" or "mean". `eligible` (periods x configurations, bool) restricts each split
    to the configurations eligible in every in-sample period; splits with fewer than two are
    dropped and ties go to the first column."""
    t, n = returns.shape
    if splits % 2 or not 2 <= splits <= t or n < 2:
        raise ValueError(f"need an even number of splits in [2, {t}] and 2+ configurations, got {splits}, {n}")
    blocks = np.array_split(np.arange(t), splits)
    count = np.array([len(b) for b in blocks], dtype=float)
    total = np.array([returns[b].sum(axis=0) for b in blocks])
    square = np.array([(returns[b] ** 2).sum(axis=0) for b in blocks])
    chosen = np.array([np.isin(np.arange(splits), c) for c in combinations(range(splits), splits // 2)], dtype=float)

    def score(weights: np.ndarray) -> np.ndarray:
        size = (weights @ count)[:, None]
        mean = weights @ total / size
        if metric == "mean":
            return mean
        sd = np.sqrt(np.maximum(weights @ square / size - mean**2, 0))
        return np.divide(mean, sd, out=np.zeros_like(mean), where=sd > 1e-12)

    inside, outside = score(chosen), score(1 - chosen)
    if eligible is None:
        allowed = np.ones((len(chosen), n), dtype=bool)
    else:
        bad = np.array([(~eligible[b]).any(axis=0) for b in blocks], dtype=float)
        allowed = chosen @ bad == 0
    keep = allowed.sum(axis=1) >= 2
    inside, outside, allowed = inside[keep], outside[keep], allowed[keep]
    if not len(inside):
        return float("nan"), np.array([])
    pick = np.where(allowed, inside, -np.inf).argmax(axis=1)
    best = outside[np.arange(len(inside)), pick][:, None]
    below = ((outside < best) & allowed).sum(axis=1)
    rank = below + (((outside == best) & allowed).sum(axis=1) + 1) / 2  # mid-rank, 1..N
    omega = rank / (allowed.sum(axis=1) + 1)
    logits = np.log(omega / (1 - omega))
    return float((logits <= 1e-12).mean()), logits


def moments(returns: np.ndarray) -> tuple[float, float, float, int]:
    """(per-period Sharpe, skew, kurtosis (normal = 3), periods)."""
    r = np.asarray(returns, dtype=float)
    sd = r.std()
    if sd <= 1e-12:
        return 0.0, 0.0, 3.0, len(r)
    z = (r - r.mean()) / sd
    return float(r.mean() / sd), float((z**3).mean()), float((z**4).mean()), len(r)


def expected_max_sharpe(variance: float, trials: int) -> float:
    """The Sharpe the best of `trials` skill-less configurations is expected to reach, given the
    variance of Sharpe ratios across them."""
    if trials < 2:
        return 0.0
    q = _NORMAL.inv_cdf
    return math.sqrt(variance) * ((1 - EULER_GAMMA) * q(1 - 1 / trials) + EULER_GAMMA * q(1 - 1 / (trials * math.e)))


def deflated_sharpe(sharpe: float, skew: float, kurtosis: float, periods: int, benchmark: float) -> float:
    """P(true Sharpe > `benchmark`), all per period. With benchmark = expected_max_sharpe this is
    the DSR; with benchmark = 0 it is the probabilistic Sharpe ratio."""
    spread = math.sqrt(1 - skew * sharpe + (kurtosis - 1) / 4 * sharpe**2)
    return _NORMAL.cdf((sharpe - benchmark) * math.sqrt(periods - 1) / spread)
