"""Forward returns, pass-vs-fail cohorts per year, and a bootstrap over years."""

from __future__ import annotations

import numpy as np
import pandas as pd

from domain.policy_screen import FAIL, NA, PASS, UNKNOWN

BLOWUP = -0.40
HORIZONS = (1, 3)
CI = (5, 95)
N_BOOT = 10_000
SEED = 20261231
MAX_GAP = pd.Timedelta(days=10)


def _entry(s: pd.Series, year: int) -> int | None:
    """Position of the close of the first trading day after `year`, or None if there is none."""
    year_end = pd.Timestamp(year, 12, 31)
    i = s.index.searchsorted(year_end, side="right")
    return i if i < len(s) and s.index[i] - year_end <= MAX_GAP else None


def ended(s: pd.Series, market: pd.Series) -> bool:
    """True when a name's series stops before the market's: it was delisted."""
    return s.index[-1] < market.index[-1] - MAX_GAP


def forward_return(
    adj: pd.Series,
    year: int,
    horizon: int,
    market: pd.Series | None = None,
    haircut: float = 0.0,
    cash: bool = False,
) -> float:
    """Total return from the entry day after `year` to the entry day after `year + horizon`, so a
    window never ends later than the day a decision made at `year + horizon` trades. NaN when
    either end is missing (e.g. the window has not finished).

    With `market`, a series that ended early is not dropped: the position ends at its last price
    less `haircut` (backtest.delisting) and the proceeds earn the market's return, or nothing with
    `cash`, to the end of the window."""
    s = adj.dropna()
    start = _entry(s, year)
    if market is not None and not s.empty and ended(s, market):
        m = market.dropna()
        i, j = _entry(m, year), _entry(m, year + horizon)
        if i is not None and j is not None and s.index[-1] < m.index[j]:
            if start is None and pd.Timestamp(year, 12, 31) - s.index[-1] > MAX_GAP:
                return np.nan  # already gone at year-end: never held
            entry = s.iloc[-1] if start is None else s.iloc[start]
            grown = 1.0 if cash else m.iloc[j] / m.asof(s.index[-1])
            return float(s.iloc[-1] * (1 - haircut) * grown / entry - 1)
    end = _entry(s, year + horizon)
    return np.nan if start is None or end is None else float(s.iloc[end] / s.iloc[start] - 1)


def settled(adj: pd.Series, market: pd.Series, haircut: float = 0.0, cash: bool = False) -> pd.Series:
    """The value of a position over time: the series itself, continued after it ends early as the
    haircut proceeds held in the market (or in cash)."""
    s, m = adj.dropna(), market.dropna()
    if s.empty or not ended(s, m):
        return s
    after = m[m.index > s.index[-1]]
    grown = 1.0 if cash else after / m.asof(s.index[-1])
    return pd.concat([s, pd.Series(s.iloc[-1] * (1 - haircut) * grown, index=after.index)])


def mark_winners(panel: pd.DataFrame) -> pd.Series:
    """Top decile of 3y return within each year's universe (names with a 3y return)."""
    cut = panel.groupby("year")["ret_3y"].transform(lambda s: s.quantile(0.9))
    return panel["ret_3y"] >= cut


def per_year(panel: pd.DataFrame, rules: list[str]) -> pd.DataFrame:
    rows = []
    for rule in rules:
        for year, g in panel.groupby("year"):
            row: dict = {"rule": rule, "year": year}
            for s, name in ((PASS, "pass"), (FAIL, "fail"), (UNKNOWN, "unknown"), (NA, "na")):
                row[f"n_{name}"] = int((g[rule] == s).sum())
            for h in HORIZONS:
                vti = g[f"vti_{h}y"].iloc[0]
                for s, name in ((PASS, "pass"), (FAIL, "fail")):
                    r = g.loc[g[rule] == s, f"ret_{h}y"].dropna()
                    row[f"{name}_{h}y_n"] = len(r)
                    row[f"{name}_{h}y"] = r.mean()
                    row[f"{name}_{h}y_excess"] = r.mean() - vti
                    row[f"{name}_{h}y_blowups"] = int((r <= BLOWUP).sum())
                    row[f"{name}_{h}y_blowup_rate"] = (r <= BLOWUP).mean() if len(r) else np.nan
                row[f"spread_{h}y"] = row[f"pass_{h}y"] - row[f"fail_{h}y"]
                row[f"blowup_diff_{h}y"] = row[f"pass_{h}y_blowup_rate"] - row[f"fail_{h}y_blowup_rate"]
            winners = g[g["winner"]]
            row["winners_failed"] = int((winners[rule] == FAIL).sum())
            row["winners_decided"] = int((~winners[rule].isin([UNKNOWN, NA])).sum())
            row["winners_undecided"] = len(winners) - row["winners_decided"]
            rows.append(row)
    return pd.DataFrame(rows)


def bootstrap_ci(values, block: int = 1) -> tuple[float, float, float, int]:
    """(mean, lo, hi, n years) of yearly values, resampling years. `block` > 1 resamples runs of
    consecutive years (circular), which respects the overlap of multi-year windows."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    n = len(v)
    if n < 2:
        return (float(v[0]) if n else np.nan), np.nan, np.nan, n
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, n, size=(N_BOOT, -(-n // block)))
    idx = ((starts[:, :, None] + np.arange(block)) % n).reshape(N_BOOT, -1)[:, :n]
    lo, hi = np.percentile(v[idx].mean(axis=1), CI)
    return float(v.mean()), float(lo), float(hi), n
