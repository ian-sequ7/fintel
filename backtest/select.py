"""
Walk-forward selection of rules and cutoffs on the stage 1 panel, with overfitting diagnostics.

    .venv/bin/python -m backtest.select [--stage1 <stage 1 output dir>] [--out <dir>] [--facts-dir <dir>]

--stage1 (the directory with panel.csv) defaults to data/local/backtest/stage1 (gitignored) and --out
to it. With --universe stage2 it defaults to data/local/backtest_stage2 (backtest.stage2).

For each test year-end Y, the configuration is chosen using only year-ends up to Y - LAG, whose 3y
outcomes have finished by the entry day of Y, then scored on Y. Configurations that fit something
(composite legs, weights, floors) fit it the same way, so every configuration's history is itself
out of sample and no return after Y - LAG + 3 years is ever read for a decision at Y.

Prior to respect (a prior course project found fixed 60/40 beat optimized portfolios out of sample;
DeMiguel, Garlappi and Uppal 2009): simple fixed rules often beat optimized ones out of sample. So the grids are fixed in backtest.factors, weights are
equal unless shrunk toward equal, and the verdict compares against holding everything.

Universe seam: the only universe inputs are the panel rows and the {ticker: {cik, sector}} mapping
given to factors.add_values. universe_history.large_universe(year=Y + 1) on main (PR #27) can
supply them for year-end Y; its price cache has adjusted closes only, so market cap and the
dividend rules need more work there. Not merged into this branch.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

from adapters import sec_facts as sf
from backtest import delisting, factors, funds, overfit, pins, prices, report, run, stage2
from backtest.outcomes import BLOWUP, bootstrap_ci, forward_return, settled
from domain.policy_screen import NA, PASS, UNKNOWN, load_config

# All pre-declared. Changing one after seeing results is another trial.
LAG = 3  # a year-end's 3y outcome is used from Y = year + LAG
MIN_TRAIN = 3  # training year-ends before the first test year
MIN_NAMES = 10  # a configuration holding fewer names in any training year cannot be selected
BLOWUP_PENALTY = 1.0  # score = 3y excess over VTI - penalty * share of holdings that blew up
TOP = 1 / 3  # composites hold the top third
MIN_LEGS = 3  # ranking legs a name needs to get a composite score
WINSOR = (0.05, 0.95)  # percentile ranks are clipped here before the normal transform
SHRINK = 0.5  # weight on equal weighting in the fitted composite
SPLITS = 16  # CSCV blocks for the monthly Sharpe version
SCORE_SPLITS = 10  # CSCV blocks on the selection score: the most the 11 finished year-ends allow
PBO_SPLITS = (8, 10, 12, 14, 16)  # sensitivity table
# Configurations evaluated by earlier runs of this analysis, each on a different build: first run,
# fund rules added, SEC tag-coverage fix, three more fund rules. Add this run's count before the next.
PRIOR_RUNS = (45, 65, 65, 71, 74)
BLOCK = 3  # block bootstrap length in years
# pre-registered delisting cases: (performance haircut, proceeds to cash, haircut unclassified ones too)
MAIN_CASE = "performance -30%, then VTI"
DELISTING_CASES = {
    MAIN_CASE: (delisting.PERFORMANCE_HAIRCUT, False, False),
    "performance 0%, then VTI": (0.0, False, False),
    "performance -100%": (1.0, False, False),
    "performance -30%, then cash": (delisting.PERFORMANCE_HAIRCUT, True, False),
    "unclassified also -30%, then VTI": (delisting.PERFORMANCE_HAIRCUT, False, True),
}

LEGS = [r.score for r in factors.REGISTRY if r.score]
SAFETY = [r for r in factors.REGISTRY if r.safety]
BASELINE = "all eligible, equal weight"


@dataclass(frozen=True)
class Config:
    name: str
    family: str
    pick: Callable[[pd.DataFrame, int], tuple[np.ndarray, str]]  # (panel, year) -> (row mask, choices)


def _key(rule: str, cutoff) -> str:
    return f"S:{rule}@{cutoff}"


def prepare(panel: pd.DataFrame) -> pd.DataFrame:
    """Add every rule status and the rank-based z-score of every leg (both cross-sectional within
    a year only)."""
    cols = {_key(r.name, c): r.passes(panel, c) for r in factors.REGISTRY for c in r.cutoffs}
    inv = NormalDist().inv_cdf
    for leg in LEGS:
        g = panel.groupby("year")[leg]
        pct = (g.rank() - 0.5) / g.transform("count")
        cols[f"z:{leg}"] = pct.clip(*WINSOR).map(inv, na_action="ignore")
    return pd.concat([panel, pd.DataFrame(cols, index=panel.index)], axis=1)


def score_of(ret_3y: pd.Series, vti_3y: float) -> tuple[float, float, float]:
    """(score, excess over VTI, blowup rate) of an equal-weighted holding; empty means VTI."""
    r = ret_3y.dropna()
    if r.empty:
        return 0.0, 0.0, 0.0
    excess, blow = float(r.mean() - vti_3y), float((r <= BLOWUP).mean())
    return excess - BLOWUP_PENALTY * blow, excess, blow


def _top(score: pd.Series) -> np.ndarray:
    chosen = score.dropna().sort_values(ascending=False, kind="stable")
    return score.index.isin(chosen.index[: round(len(chosen) * TOP)])


def composite(rows: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Weighted mean of the available leg z-scores; NaN for names with too few legs."""
    legs = [leg for leg, w in weights.items() if w > 0]
    z = rows[[f"z:{leg}" for leg in legs]].to_numpy(dtype=float)
    w = np.where(np.isnan(z), 0.0, [weights[leg] for leg in legs])
    have = (w > 0).sum(axis=1)
    total = w.sum(axis=1)
    value = np.divide((np.nan_to_num(z) * w).sum(axis=1), total, out=np.full(len(z), np.nan), where=total > 0)
    return pd.Series(np.where(have >= min(MIN_LEGS, len(legs)), value, np.nan), index=rows.index)


def history(panel: pd.DataFrame, year: int) -> pd.DataFrame:
    """The only rows a decision at year-end `year` may learn from."""
    return panel[panel["year"] <= year - LAG]


def leg_edges(past: pd.DataFrame) -> dict[str, float]:
    """Mean yearly score of each leg's top third minus that of holding everything."""
    edges = {}
    for leg in LEGS:
        diffs = [
            score_of(g.loc[_top(g[f"z:{leg}"]), "ret_3y"], g["vti_3y"].iloc[0])[0]
            - score_of(g["ret_3y"], g["vti_3y"].iloc[0])[0]
            for _, g in past.groupby("year")
        ]
        edges[leg] = float(np.mean(diffs)) if diffs else 0.0
    return edges


def leg_weights(past: pd.DataFrame, kind: str) -> dict[str, float]:
    """ "equal": every leg. "chosen": equal weight on the legs with a positive past edge. "shrunk":
    SHRINK * equal + (1 - SHRINK) * edge-proportional. No past or no positive edge: equal."""
    equal = {leg: 1 / len(LEGS) for leg in LEGS}
    if kind == "equal":
        return equal
    good = {leg: e for leg, e in leg_edges(past).items() if e > 0}
    if not good:
        return equal
    if kind == "chosen":
        return {leg: 1 / len(good) for leg in good}
    return {leg: SHRINK * equal[leg] + (1 - SHRINK) * good.get(leg, 0.0) / sum(good.values()) for leg in LEGS}


def floor_choice(past: pd.DataFrame) -> dict[str, object]:
    """Per safety rule, the cutoff whose passers blew up least relative to its failers in the
    past; a rule that never reduced blowups is not used."""
    r = past.dropna(subset=["ret_3y"])
    blew = r["ret_3y"] <= BLOWUP
    chosen = {}
    for rule in SAFETY:
        diffs = {}
        for c in rule.cutoffs:
            passed, failed = r[_key(rule.name, c)] == PASS, r[_key(rule.name, c)] == "FAIL"
            if passed.any() and failed.any():
                diffs[c] = blew[passed].mean() - blew[failed].mean()
        if diffs and min(diffs.values()) < 0:
            chosen[rule.name] = min(diffs, key=diffs.get)
    return chosen


def _fixed(column: str) -> Callable:
    return lambda panel, year: ((panel.loc[panel["year"] == year, column] == PASS).to_numpy(), "")


def _composite(kind: str, floors: bool) -> Callable:
    def pick(panel: pd.DataFrame, year: int) -> tuple[np.ndarray, str]:
        rows, past = panel[panel["year"] == year], history(panel, year)
        weights = leg_weights(past, kind)
        score = composite(rows, weights)
        detail = "legs: " + ", ".join(leg for leg, w in weights.items() if w > 0) if kind == "chosen" else ""
        if floors:
            chosen = floor_choice(past)
            for rule, cutoff in chosen.items():
                score = score.where(rows[_key(rule, cutoff)].isin([PASS, NA]))
            detail = "floors: " + (", ".join(f"{k}@{v}" for k, v in chosen.items()) or "none (no history)")
        return _top(score), detail

    return pick


def configs() -> list[Config]:
    """Every configuration tried. Order breaks ties, so the simplest come first."""
    out = [
        Config("current gate set", "(b) current gates", _fixed("composite_cur")),
        Config("proposed gate set", "(b) proposed gates", _fixed("composite_new")),
        Config("composite, equal weight", "(c) composite", _composite("equal", False)),
        Config("composite, chosen legs", "(c) composite", _composite("chosen", False)),
        Config("composite, shrunk weights", "(c) composite", _composite("shrunk", False)),
        Config("floors + equal-weight composite", "(d) floors + rank", _composite("equal", True)),
    ]
    for r in factors.REGISTRY:
        out += [Config(f"{r.name}@{c}", r.name, _fixed(_key(r.name, c))) for c in r.cutoffs]
    return out


def holdings(panel: pd.DataFrame, cfgs: list[Config]) -> tuple[pd.DataFrame, dict]:
    """(rows x configuration boolean frame, {(configuration, year): fitted choices})."""
    held = {c.name: np.zeros(len(panel), dtype=bool) for c in cfgs}
    details = {}
    for year in sorted(panel["year"].unique()):
        at = (panel["year"] == year).to_numpy()
        for c in cfgs:
            held[c.name][at], details[c.name, int(year)] = c.pick(panel, year)
    held[BASELINE] = np.ones(len(panel), dtype=bool)
    return pd.DataFrame(held, index=panel.index), details


def yearly_scores(panel: pd.DataFrame, held: pd.DataFrame) -> pd.DataFrame:
    """One row per configuration and year-end."""
    rows = []
    for year, g in panel.groupby("year"):
        mask = held.loc[g.index]
        for name in held.columns:
            score, excess, blow = score_of(g.loc[mask[name], "ret_3y"], g["vti_3y"].iloc[0])
            if pd.isna(g["vti_3y"].iloc[0]):
                score = excess = blow = np.nan
            rows.append((name, int(year), int(mask[name].sum()), score, excess, blow))
    return pd.DataFrame(rows, columns=["config", "year", "n", "score", "excess", "blowup"])


def select_year(yearly: pd.DataFrame, names: list[str], year: int, lag: int = LAG) -> tuple[str, float] | None:
    """(winner, its training score) for a decision at `year`, from year-ends <= year - lag only."""
    train = yearly[yearly["year"] <= year - lag]
    train = train[train["config"].isin(names)]
    if train["year"].nunique() < MIN_TRAIN:
        return None
    g = train.groupby("config")
    score = g["score"].mean()[g["n"].min() >= MIN_NAMES].reindex(names).dropna()
    return None if score.empty else (score.idxmax(), float(score.max()))


def walk_forward(yearly: pd.DataFrame, names: list[str], lag: int = LAG) -> pd.DataFrame:
    """One row per test year-end: the pick, its training score and what it then did."""
    at = yearly.set_index(["config", "year"])
    rows = []
    for year in sorted(yearly["year"].unique()):
        if not (pick := select_year(yearly, names, year, lag)):
            continue
        winner, train_score = pick
        out = at.loc[(winner, year)]
        rows.append(
            {"year": int(year), "winner": winner, "train_score": train_score, "n": int(out["n"]),
             "oos_score": out["score"], "oos_excess": out["excess"], "oos_blowup": out["blowup"]}
        )  # fmt: skip
    return pd.DataFrame(rows)


def monthly_excess(panel: pd.DataFrame, held: pd.DataFrame, adj: pd.DataFrame) -> pd.DataFrame:
    """Months x configuration: return over VTI of holding each year-end's names, equal weight
    rebalanced monthly, for the next calendar year. No names means VTI (zero excess). These
    periods do not overlap, unlike the 3y windows."""
    monthly = factors.month_end_returns(adj)
    parts = []
    for year, g in panel.groupby("year"):
        window = monthly[monthly.index.year == year + 1]
        r = window[g["ticker"].tolist()].to_numpy()
        m = held.loc[g.index].to_numpy()
        have = (~np.isnan(r)).astype(float) @ m
        port = np.divide(np.nan_to_num(r) @ m, have, out=np.full(have.shape, np.nan), where=have > 0)
        excess = np.nan_to_num(port - window["VTI"].to_numpy()[:, None])
        parts.append(pd.DataFrame(excess, index=window.index, columns=held.columns))
    return pd.concat(parts)


def pbo_table(yearly: pd.DataFrame, monthly: pd.DataFrame, names: list[str]) -> dict[int, tuple[float, float]]:
    """{blocks: (PBO on the selection score with the min-names rule, PBO on monthly Sharpe)}; NaN
    where there are fewer periods than blocks."""
    done = yearly[yearly["config"].isin(names)].dropna(subset=["score"])
    score = done.pivot(index="year", columns="config", values="score")[names].to_numpy()
    enough = done.pivot(index="year", columns="config", values="n")[names].to_numpy() >= MIN_NAMES
    return {
        s: (
            overfit.pbo(score, s, "mean", enough)[0] if s <= len(score) else np.nan,
            overfit.pbo(monthly[names].to_numpy(), s)[0] if s <= len(monthly) else np.nan,
        )
        for s in PBO_SPLITS
    }


def diagnostics(panel, held, yearly, wf, adj, names: list[str]) -> dict:
    monthly = monthly_excess(panel, held, adj)
    table = pbo_table(yearly, monthly, names)
    sharpes = [overfit.moments(monthly[n])[0] for n in names]
    variance = float(np.var(sharpes, ddof=1))
    total = sum(PRIOR_RUNS) + len(names)
    hurdles = {n: overfit.expected_max_sharpe(variance, n) for n in (len(names), total)}

    def dsr(series: pd.Series) -> dict:
        s, skew, kurt, t = overfit.moments(series)
        return {
            "sharpe": s * np.sqrt(12),
            "months": t,
            "psr": overfit.deflated_sharpe(s, skew, kurt, t, 0.0),
            "dsr_run": overfit.deflated_sharpe(s, skew, kurt, t, hurdles[len(names)]),
            "dsr": overfit.deflated_sharpe(s, skew, kurt, t, hurdles[total]),  # headline: all runs
        }

    full = yearly[yearly["config"].isin(names)].dropna(subset=["score"]).groupby("config")
    full_score = full["score"].mean()[full["n"].min() >= MIN_NAMES].reindex(names).dropna()
    # what would be adopted today, and what an in-sample search over every year would report
    latest = select_year(yearly, names, int(panel["year"].max()))[0]
    best = full_score.idxmax()
    stitched = pd.concat([monthly.loc[monthly.index.year == r.year + 1, r.winner] for r in wf.itertuples()])
    return {
        # the verdict is governed by the worse of the two pre-registered versions
        "pbo": float(np.nanmax([table[SCORE_SPLITS][0], table[SPLITS][1]])),
        "pbo_score": table[SCORE_SPLITS][0],
        "pbo_sharpe": table[SPLITS][1],
        "pbo_table": table,
        "trials": len(names),
        "total_trials": total,
        "hurdles": {n: h * np.sqrt(12) for n, h in hurdles.items()},
        "latest": latest,
        "latest_stats": dsr(monthly[latest]),
        "best": best,
        "best_score": float(full_score.max()),
        "best_stats": dsr(monthly[best]),
        "oos_stats": dsr(stitched),
    }


def status_column(config: str) -> str | None:
    """The panel column holding a configuration's statuses; None for the composites, which have none."""
    if config.startswith("composite") or config.startswith("floors"):
        return None
    return {"current gate set": "composite_cur", "proposed gate set": "composite_new"}.get(config, f"S:{config}")


def unknown_by_year(panel: pd.DataFrame, column: str) -> tuple[float, pd.Series]:
    """(share of applicable name-years decided, UNKNOWN share per year-end). N/A is not applicable."""
    applicable = panel[column] != NA
    unknown = panel.loc[applicable, column] == UNKNOWN
    return float(1 - unknown.mean()), unknown.groupby(panel.loc[applicable, "year"]).mean()


def coverage(panel: pd.DataFrame) -> dict[str, tuple[float, float, float]]:
    """Per rule, at its first cutoff: (share decided, lowest and highest yearly UNKNOWN share)."""
    out = {}
    for r in factors.REGISTRY:
        share, by_year = unknown_by_year(panel, _key(r.name, r.cutoffs[0]))
        out[r.name] = (share, float(by_year.min()), float(by_year.max()))
    return out


def compare(yearly: pd.DataFrame, wf: pd.DataFrame) -> pd.DataFrame:
    """Walk-forward picks and baselines over the same test years, with 3y block-bootstrap CIs."""
    tested = wf.dropna(subset=["oos_score"])
    years = tested["year"]
    zero = np.zeros(len(years))
    at = yearly.set_index(["config", "year"])
    series = {"walk-forward pick": tested[["oos_score", "oos_excess", "oos_blowup"]].to_numpy()}
    for name in (BASELINE, "current gate set", "composite, equal weight"):
        series[name] = at.loc[name].loc[years, ["score", "excess", "blowup"]].to_numpy()
    series["VTI"] = np.column_stack([zero, zero, zero])
    rows = []
    for name, v in series.items():
        row: dict = {"portfolio": name, "years": len(years)}
        for i, k in enumerate(("score", "excess", "blowup")):
            row[k], row[f"{k}_lo"], row[f"{k}_hi"], _ = bootstrap_ci(v[:, i], block=BLOCK)
        diff = series["walk-forward pick"] - v
        for i, k in enumerate(("score", "excess")):
            row[f"pick_minus_{k}"], row[f"pick_minus_{k}_lo"], row[f"pick_minus_{k}_hi"], _ = bootstrap_ci(
                diff[:, i], block=BLOCK
            )
        rows.append(row)
    return pd.DataFrame(rows)


def verdict(mean: float, low: float, pbo: float, dsr: float) -> str:
    """ "yes": the pick's lead and its whole interval are above zero, PBO < 0.5 and DSR > 0.95.
    "no": no lead on average. Anything else, including a lead whose interval reaches zero:
    "can't tell"."""
    if mean <= 0:
        return "no"
    return "yes" if low > 0 and pbo < 0.5 and dsr > 0.95 else "can't tell"


def verdicts(table: pd.DataFrame, pbo: float, dsr: float) -> dict[tuple[str, str], str]:
    """{(baseline, "score" | "excess"): verdict}."""
    by_name = table.set_index("portfolio")
    return {
        (base, m): verdict(by_name.at[base, f"pick_minus_{m}"], by_name.at[base, f"pick_minus_{m}_lo"], pbo, dsr)
        for base in (BASELINE, "VTI")
        for m in ("score", "excess")
    }


def select(panel: pd.DataFrame, adj: pd.DataFrame) -> dict:
    """The whole analysis on a panel that already carries factors.add_values columns."""
    panel = prepare(panel.reset_index(drop=True))
    cfgs = configs()
    names = [c.name for c in cfgs]
    held, details = holdings(panel, cfgs)
    yearly = yearly_scores(panel, held)
    wf = walk_forward(yearly, names)
    table = compare(yearly, wf)
    diag = diagnostics(panel, held, yearly, wf, adj, names)
    return {
        "panel": panel,
        "configs": cfgs,
        "details": details,
        "yearly": yearly,
        "wf": wf,
        "table": table,
        "diag": diag,
        "wf_embargo": walk_forward(yearly, names, LAG + 1),
        "coverage": coverage(panel),
        "verdicts": verdicts(table, diag["pbo"], diag["latest_stats"]["dsr"]),
    }


def _pct(v: float) -> str:
    return "n/a" if pd.isna(v) else f"{100 * v:+.1f}"


def _ci(row, key: str) -> str:
    return f"{_pct(row[key])} [{_pct(row[f'{key}_lo'])}, {_pct(row[f'{key}_hi'])}]"


def _stats(s: dict) -> str:
    return (
        f"annualized Sharpe of excess over VTI {s['sharpe']:.2f} on {s['months']} months; "
        f"PSR {s['psr']:.2f}; DSR {s['dsr']:.2f} (all runs), {s['dsr_run']:.2f} (this run only)"
    )


def _unknown_at(panel: pd.DataFrame, config: str, year: int) -> str:
    column = status_column(config)
    return "n/a" if column is None else f"{unknown_by_year(panel, column)[1].get(year, 0.0):.0%}"


def _pick_coverage(panel: pd.DataFrame, config: str, count: int) -> str:
    column = status_column(config)
    if column is None:
        return f"`{config}` (picked {count}x): a composite, no single status"
    share, by_year = unknown_by_year(panel, column)
    return (
        f"`{config}` (picked {count}x): decides {share:.0%} of applicable name-years, "
        f"{by_year.min():.0%} to {by_year.max():.0%} UNKNOWN by year"
    )


def _flag_line(meta: dict) -> str:
    if not meta.get("flagged"):
        return ""
    years = ", ".join(map(str, meta["flagged"]))
    return (
        f"\n\n**FLAG: at year-end(s) {years} more than 5% of names have no price series or died before the "
        "year-end with no outcome.** Every result here that trains or tests on them keeps some survivorship bias."
    )


def _trained_on(meta: dict, year: int) -> str:
    flagged = [y for y in meta.get("flagged", []) if y <= year - LAG]
    text = f"{meta['first']}-{year - LAG}"
    return f"{text} (flagged: {', '.join(map(str, flagged))})" if flagged else text


def cohort_section(meta: dict) -> str:
    """Stage 2 only: the pre-registered counts per year-end."""
    counts = meta["cohorts"].copy()
    counts["missing_rate"] = counts["missing_rate"].map("{:.1%}".format)
    counts["flagged"] = counts["flagged"].map({True: "FLAG", False: ""})
    table = report._table(list(counts.columns), counts.astype(object).values.tolist())
    return (
        "## Cohorts per year-end\n\n`entries` is large_universe before D1, `in_panel` after it. Names with no price "
        "series, or whose series ended before the year-end, cannot be held; together they are `missing_rate`. "
        "Series that start later are counted apart. `cap_unknown` names are kept with D1 UNKNOWN. `without_exchange` names can only "
        f"be classified on delisting by symbol and price.\n\n{table}\n\nCoverage per rule and year is in "
        "coverage_by_year.csv.\n"
    )


def _universe_section(meta: dict) -> str:
    size = f"({meta['name_years']} name-years, {meta['first']}-{meta['last']})"
    if "cohorts" in meta:
        return f"## Universe\n\nRun on {meta['source']} {size}.\n{meta['universe_note']}"
    return f"""## Universe and integration

Run on {meta["source"]} via the stage 1 panel {size}.
The universe enters only through the panel and `factors.add_values(panel, prices, companies, load_facts, cfg)`.
To use `universe_history.large_universe(year=Y + 1)` (main, PR #27; cutoff 31 December Y): build the panel rows
for its entries (cik, ticker) and take prices from its `load_prices`. Its cache returns adjusted closes only, so
the dividend streak (needs the unadjusted close too) and delisting returns need work there. Not merged here."""


def coverage_by_year(panel: pd.DataFrame) -> pd.DataFrame:
    """UNKNOWN share per rule (first cutoff) and year-end."""
    rows = [
        (r.name, int(year), float(share))
        for r in factors.REGISTRY
        for year, share in unknown_by_year(panel, _key(r.name, r.cutoffs[0]))[1].items()
    ]
    return pd.DataFrame(rows, columns=["rule", "year", "unknown_share"])


def render(res: dict, meta: dict) -> str:
    wf, table, diag, yearly = res["wf"], res["table"], res["diag"], res["yearly"]
    family = {c.name: c.family for c in res["configs"]}
    tested = wf.dropna(subset=["oos_score"])
    gates = yearly[(yearly["config"] == "current gate set") & yearly["year"].isin(tested["year"])]
    gate_years = "; ".join(f"{r.year}: {_pct(r.excess)} on {r.n} names" for r in gates.itertuples())
    mark = {year: f"{year} *" for year in meta.get("flagged", [])}
    wins = report._table(
        ["year-end Y", "trained on", "pick", "IS score", "OOS score", "OOS excess", "OOS blowup", "names", "UNKNOWN that year", "fitted choices"],
        [
            [mark.get(r.year, r.year), _trained_on(meta, r.year), r.winner, _pct(r.train_score), _pct(r.oos_score),
             _pct(r.oos_excess), _pct(r.oos_blowup), r.n, _unknown_at(res["panel"], r.winner, r.year), res["details"][r.winner, r.year] or "-"]
            for r in wf.itertuples()
        ],
    )  # fmt: skip
    oos = report._table(
        ["portfolio", "score", "3y excess over VTI", "blowup rate", "pick minus this: score", "pick minus this: excess"],
        [
            [r["portfolio"], _ci(r, "score"), _ci(r, "excess"), _ci(r, "blowup"),
             "-" if r["portfolio"] == "walk-forward pick" else _ci(r, "pick_minus_score"),
             "-" if r["portfolio"] == "walk-forward pick" else _ci(r, "pick_minus_excess")]
            for _, r in table.iterrows()
        ],
    )  # fmt: skip
    picks = Counter(wf["winner"])
    by_family = Counter(family[w] for w in wf["winner"])
    stability = report._table(
        ["configuration", "picked", "of decision year-ends"], [[k, v, len(wf)] for k, v in picks.most_common()]
    )
    families = ", ".join(f"{k}: {v}" for k, v in by_family.most_common())
    floors = Counter(
        item
        for year in wf["year"]
        for item in res["details"]["floors + equal-weight composite", year].removeprefix("floors: ").split(", ")
    )
    legs = Counter(
        item
        for year in wf["year"]
        for item in res["details"]["composite, chosen legs", year].removeprefix("legs: ").split(", ")
    )
    done = yearly.dropna(subset=["score"]).groupby("config", sort=False)
    every = done[["score", "excess", "blowup", "n"]].mean().reindex([c.name for c in res["configs"]] + [BASELINE])
    thin = done["n"].min()
    thin = [f"`{c.name}`" for c in res["configs"] if thin[c.name] < MIN_NAMES]
    trials = report._table(
        ["configuration", "avg names", "score", "3y excess", "blowup rate"],
        [[k, f"{r.n:.0f}", _pct(r.score), _pct(r.excess), _pct(r.blowup)] for k, r in every.iterrows()],
    )
    evidence = report._table(
        [
            "rule",
            "source",
            "definition grade",
            "published performance",
            "coverage",
            "UNKNOWN per year",
            "cutoffs tried",
            "times picked",
        ],
        [
            [
                r.name,
                r.source,
                *funds.EVIDENCE[r.name],
                f"{res['coverage'][r.name][0]:.0%}",
                "{1:.0%} to {2:.0%}".format(*res["coverage"][r.name]),
                len(r.cutoffs),
                by_family[r.name],
            ]
            for r in factors.REGISTRY
        ],
    )
    legs_text = ", ".join(f"{k} ({v})" for k, v in legs.most_common())
    floors_text = ", ".join(f"{k} ({v})" for k, v in floors.most_common())
    embargo = res["wf_embargo"].dropna(subset=["oos_score"])
    by_name = table.set_index("portfolio")
    verdict_table = report._table(
        ["against", "measure", "pick minus baseline [90% CI]", "verdict"],
        [
            [base, "score" if m == "score" else "3y excess return", _ci(by_name.loc[base], f"pick_minus_{m}"), v]
            for (base, m), v in res["verdicts"].items()
        ],
    )
    picked = "; ".join(_pick_coverage(res["panel"], name, count) for name, count in Counter(wf["winner"]).most_common())
    pbo_rows = report._table(
        ["blocks S", "PBO on the selection score", "PBO on monthly Sharpe"],
        [
            [k, "n/a (fewer year-ends)" if pd.isna(a) else f"{a:.2f}", f"{b:.2f}"]
            for k, (a, b) in diag["pbo_table"].items()
        ],
    )

    return f"""# Rule and cutoff selection, walk-forward

{meta.get("banner", report.BANNER)}

{meta.get("bias_note", "Selection does not remove this bias: every configuration is drawn from the same survivors.")}

## Verdicts: does the walk-forward pick beat the baseline out of sample?

{verdict_table}

Over {len(tested)} test year-ends ({tested["year"].min()}-{tested["year"].max()}, overlapping 3y windows); differences in
percentage points with a 90% block bootstrap. PBO {diag["pbo"]:.2f} (the worse of selection score
{diag["pbo_score"]:.2f} and monthly Sharpe {diag["pbo_sharpe"]:.2f}); DSR of today's pick
{diag["latest_stats"]["dsr"]:.2f} at N = {diag["total_trials"]}. "yes" needs the whole interval above zero, PBO < 0.5 and
DSR > 0.95; "no" means no lead on average; anything else is "can't tell". The score charges single-name
losses of {-100 * BLOWUP:.0f}%+ only to stock portfolios (an index holding charges VTI nothing), so the VTI score
row leans against any stock rule.

**Coverage of what was picked (a rule ranks only the names it can decide): {picked}.**

{meta.get("caveat", "This is about this survivor sample. It is not a reason to change a rule.")}{_flag_line(meta)}

## Method

- Score of a holding = mean 3y return minus VTI, minus {BLOWUP_PENALTY:g} x the share of names at or below {100 * BLOWUP:.0f}%.
- At year-end Y the pick is the configuration with the best mean score over year-ends up to Y - {LAG},
  among those holding at least {MIN_NAMES} names every training year; at least {MIN_TRAIN} training years.
  A 3y window runs from the first trading day after its year-end to the first trading day three years later,
  so the last training window closes on the entry day of Y. Stage 1's report.md and panel.csv use the same
  windows.
- Composite: per-year percentile ranks, clipped to {WINSOR[0]:.0%}-{WINSOR[1]:.0%}, turned into normal z-scores and
  averaged; top third held. Legs: {", ".join(LEGS)}. A name needs {MIN_LEGS} legs. Fitted weights are
  {SHRINK:g} x equal + {1 - SHRINK:g} x past-edge-proportional; with no past or no positive edge, equal.
- Floors: for each safety rule ({", ".join(r.name for r in SAFETY)}), the cutoff whose passers blew up
  least relative to failers in the past; dropped if it never reduced blowups.

## Winner per test year

Year-ends after {int(tested["year"].max())} have no finished 3y window yet.

{wins}

## Out of sample vs baselines (percentage points, same years, 90% CI, {BLOCK}-year block bootstrap)

{oos}{_flag_line(meta)}

The current gate set's row is an average of very uneven years, some on a handful of names (3y excess over
VTI by test year-end): {gate_years}. Do not read that mean as its expected return.

## Overfitting diagnostics

- Configurations in this run: **{diag["trials"]}** (baselines not counted).
- Research iterations: **{len(PRIOR_RUNS) + 1}** builds of this analysis have been run, evaluating
  {" + ".join(map(str, PRIOR_RUNS))} + {diag["trials"]} = **{diag["total_trials"]}** configurations. Most repeat across builds, so this is an
  upper bound; it is the N used for the headline DSR. The choices made between builds (rules added, tag
  fallbacks, review fixes) were made after seeing results.
- Earlier results, disclosed: monthly-Sharpe PBO was 0.49 on the first build and 0.57 on the 65-configuration
  build before the SEC tag-coverage fix, then 0.45 and 0.44. It moves with small data changes.
- PBO (Bailey, Borwein, Lopez de Prado and Zhu 2017, CSCV), two versions; 0.5 is what picking at random gives.
  Selection score: mean yearly score, a configuration eligible in a split only if it held {MIN_NAMES}+ names in
  every in-sample year, {SCORE_SPLITS} blocks of year-ends (overlapping 3y windows leak across the split, so
  read it as optimistic). Monthly Sharpe: excess return over VTI, annual rebalancing, {SPLITS} blocks.
- **Disclosed switch:** the primary PBO was monthly Sharpe at first and was moved to the selection score after
  results had been seen (a review asked for it). The score version is the lower one here, so the verdict is
  governed by the WORSE (higher) of the two.

{pbo_rows}

- Deflated Sharpe ratio (Bailey and Lopez de Prado 2014), hurdle = expected best of N skill-less trials,
  annualized: {", ".join(f"{h:.2f} at N = {n}" for n, h in diag["hurdles"].items())}.
  - Today's pick, `{diag["latest"]}` (full monthly history): {_stats(diag["latest_stats"])}.
  - Best in-sample over all years, `{diag["best"]}` (score {_pct(diag["best_score"])}): {_stats(diag["best_stats"])}.
  - The walk-forward pick sequence (stitched): {_stats(diag["oos_stats"])}.
- In sample vs out of sample, mean over test years: IS score {_pct(tested["train_score"].mean())}, OOS score
  {_pct(tested["oos_score"].mean())} (different years, so part of any gap is the market).
- Embargo check (train up to Y - {LAG + 1}): {len(embargo)} test years, mean OOS score {_pct(embargo["oos_score"].mean())},
  excess {_pct(embargo["oos_excess"].mean())}; picks: {", ".join(f"{k} ({v})" for k, v in Counter(res["wf_embargo"]["winner"]).most_common())}.

## Stability of the selection

{stability}

By family: {families}.
Legs the "chosen legs" composite used across decision year-ends: {legs_text}.
Floors chosen across decision year-ends: {floors_text}.

Not selectable for any decision that trains on a year-end where they held fewer than {MIN_NAMES} names:
{", ".join(thin) or "none"}.

## Published evidence by rule

Grades and findings are copied from definitions.md (compiled 2026-12-31). EXCERPT means the provider's
document was seen only through search excerpts; re-check those thresholds before relying on them. McLean and
Pontiff (2016): long-short returns of 97 predictors were 58% lower after publication. Hou, Xue and Zhang (HXZ)
replicate over the whole 1967-2014 sample; that is not a post-publication test. No source there establishes
which rules the best-performing hedge funds use: "what top funds use" is UNVERIFIED.

{evidence}

## Every configuration, all finished years (IN SAMPLE: do not pick from this table)

{trials}

{_universe_section(meta)}

## Limits

- Few test years with overlapping windows: the intervals are rough and probably too narrow.
- Monthly series assume monthly rebalancing within the year, no costs or taxes; names whose prices stop drop out.
- Dividends are implied from Yahoo's adjusted and split-adjusted closes, summed by calendar year; special
  dividends and payment-date shifts can break a streak. Yields under {factors.DIVIDEND_MIN_STEP:.2%} per payment are missed.
- Prices load from 2000, so beta, momentum and streaks are shorter or UNKNOWN in the first years.
- G4 (PEG) and G6 (beats) are still untested.
- Fund rules are yearly long-only equal-weight builds with the proxies listed in backtest/funds.py, not the
  published factors. Full QMJ and the CRSP investability screens are not built (no CPI, volume or float data).
  Sector exclusions (financials, utilities, REITs) use TODAY's sector labels, not point-in-time ones, and the
  labels cover only part of the universe, so the exclusions are incomplete.
- Coverage counts a rule as decided when it returns PASS or FAIL. dividend_growers and dividend_100 count a
  name with missing inputs as FAIL.
- Dividend 100's two cutoffs (top 100 and the 200 member buffer) hold the same names in every year-end with a
  finished 3y window, because fewer than 100 names are eligible then. Both are counted as trials, which
  slightly lowers the DSR.
- {meta.get("limits_note", "The stage 1 limits in report.md all apply.")}
- Robustness choices (ranks and winsorizing rather than fitted moments; no covariance is estimated) follow a
  prior course project, which found fixed 60/40 beat optimized portfolios out of sample; DeMiguel et al. (2009);
  Arnott, Harvey and Markowitz (2019), "A backtesting protocol in the era of machine learning".
"""


def load_panel(stage1: Path, facts_dir: Path) -> tuple[pd.DataFrame, dict, dict]:
    """(stage 1 panel with factor values, prices, names whose series ended early)."""
    # "N/A" is a rule status, not a missing value
    panel = pd.read_csv(stage1 / "panel.csv", keep_default_na=False, na_values=[""])
    universe = {c["ticker"]: c for c in json.loads(run.UNIVERSE.read_text())["tickers"]}
    px = prices.load(sorted(panel["ticker"].unique()) + [run.BENCHMARK])
    panel = factors.add_values(panel, px, universe, lambda cik: run.load_facts(facts_dir, cik), load_config())
    held = {t: universe[t] for t in panel["ticker"].unique()}
    return panel, px, delisting.find(px, run.BENCHMARK, held)


def with_returns(
    panel: pd.DataFrame,
    px: dict,
    gone: dict,
    haircut: float = delisting.PERFORMANCE_HAIRCUT,
    cash: bool = False,
    unclassified_too: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(panel with 3y returns, price frame for the monthly series) under one delisting case.
    Returns are recomputed so that windows close on entry days and no dead name drops out."""
    adj = px["adj"]
    market = adj[run.BENCHMARK].dropna()
    cut = {t: haircut if unclassified_too else d.haircut(haircut) for t, d in gone.items()}
    ret = [forward_return(adj[t], y, 3, market, cut.get(t, 0.0), cash) for t, y in zip(panel["ticker"], panel["year"])]
    vti = {y: forward_return(market, y, 3) for y in panel["year"].unique()}
    values = adj.copy()
    for t in cut:
        values[t] = settled(adj[t], market, cut[t], cash).reindex(values.index)
    return panel.assign(ret_3y=ret, vti_3y=panel["year"].map(vti)), values


def delisting_section(gone: dict, cases: dict[str, dict]) -> str:
    """Report text: how many series ended early and what each pre-registered case gives."""
    counts = report._table(["classification path", "names"], [list(kv) for kv in delisting.path_counts(gone).items()])
    head = f"## Delisted names\n\n{counts}\n\nA name meeting several signals is counted under each.\n\n"
    if not gone:
        return head + (
            "No price series ended before the market's in this universe, so every pre-registered delisting case "
            f"({'; '.join(DELISTING_CASES)}) gives the main result.\n"
        )
    performance = sum(d.performance for d in gone.values())
    rows = []
    for name, res in cases.items():
        row = res["table"].set_index("portfolio").loc[BASELINE]
        calls = ", ".join(f"{base.split(',')[0]} {m}: {v}" for (base, m), v in res["verdicts"].items())
        rows.append([name, _ci(row, "pick_minus_score"), _ci(row, "pick_minus_excess"), calls])
    table = report._table(["case", "pick minus equal weight: score", "excess", "verdicts"], rows)
    return head + (
        f"{len(gone)} series ended early: {performance} performance-related, {len(gone) - performance} merger or "
        f'acquisition (evidence per name in select_delistings.csv). The main result is "{MAIN_CASE}".\n\n{table}\n'
    )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--universe", choices=("stage1", "stage2"), default="stage1")
    ap.add_argument("--stage1", type=Path, help="directory holding panel.csv (backtest.run's output)")
    ap.add_argument("--out", type=Path, help="default: the --stage1 directory")
    ap.add_argument("--facts-dir", type=Path)
    ap.add_argument("--universe-data-dir", type=Path, help="stage2: universe_history's data directory")
    ap.add_argument("--bank-detection", choices=("sic", "sector"), default="sic", help="stage2 only")
    a = ap.parse_args(argv)
    second = a.universe == "stage2"
    universe_dir = (a.universe_data_dir or stage2.UNIVERSE_DIR).expanduser()
    stage1 = (a.stage1 or (stage2.default_out(a.bank_detection) if second else run.DEFAULT_OUT)).expanduser().resolve()
    out = (a.out or stage1).expanduser().resolve()
    facts_dir = (a.facts_dir or (stage2.FACTS_DIR if second else sf.CACHE_DIR)).expanduser()
    if out.is_relative_to(run.ROOT) and not out.is_relative_to(run.LOCAL):
        ap.error("inside the repository --out must be under data/local/: results contain vendor-derived data")
    if second:
        panel, px, gone = stage2.load_panel(stage1, facts_dir, universe_dir, a.bank_detection)
    else:
        panel, px, gone = load_panel(stage1, facts_dir)
    cases = {MAIN_CASE: select(*with_returns(panel, px, gone))}
    if gone:
        for name, case in DELISTING_CASES.items():
            if name != MAIN_CASE:
                cases[name] = select(*with_returns(panel, px, gone, *case))
    res = cases[MAIN_CASE]
    meta = {"source": "today's config/universe.json", "name_years": len(panel),
            "first": int(panel["year"].min()), "last": int(panel["year"].max())}  # fmt: skip
    extra = ""
    if second:
        meta |= stage2.report_meta(stage1)
        if a.bank_detection == "sector":
            meta["banner"] += " SENSITIVITY RUN: banks and insurers detected from today's sector labels, not SIC."
        extra = "\n" + cohort_section(meta)
    out.mkdir(parents=True, exist_ok=True)
    (out / "select_report.md").write_text(render(res, meta) + "\n" + delisting_section(gone, cases) + extra)
    res["wf"].to_csv(out / "select_picks.csv", index=False)
    res["yearly"].to_csv(out / "select_yearly.csv", index=False)
    res["table"].to_csv(out / "select_oos.csv", index=False)
    columns = ["ticker", "kind", "evidence", "last_date", "last_price"]
    rows = [(t, d.kind, d.evidence, d.last_date, d.last_price) for t, d in gone.items()]
    pd.DataFrame(rows, columns=columns).to_csv(out / "select_delistings.csv", index=False)
    if second:
        coverage_by_year(res["panel"]).to_csv(out / "coverage_by_year.csv", index=False)
        meta["cohorts"].to_csv(out / "cohorts.csv", index=False)
        pins.write(out, facts_dir, price_dir=stage2.vendor_dir(stage1), universe_dir=universe_dir)
    else:
        pins.write(out, facts_dir)
    d = res["diag"]
    calls = "; ".join(f"{base} {m}: {v}" for (base, m), v in res["verdicts"].items())
    print(f"{d['trials']} configurations ({d['total_trials']} over all runs); PBO {d['pbo']:.2f}; "
          f"DSR {d['latest_stats']['dsr']:.2f} ({d['latest']}); {calls} -> {out / 'select_report.md'}")  # fmt: skip


if __name__ == "__main__":
    main()
