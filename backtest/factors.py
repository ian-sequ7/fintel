"""
Registry of candidate rules for walk-forward selection (backtest.select).

Every rule is a point-in-time pass/fail on one name-year with a small cutoff grid fixed here,
taken from published or current practice. Do not tune the grids on results: each added cutoff is
another trial that the overfitting diagnostics must be told about.

The input is the stage 1 panel (one row per ticker and year-end) plus the columns of add_values,
which only use facts filed, and prices dated, on or before that year-end.

Fund and academic definitions (with their sources and proxies) are in backtest.funds.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from backtest import funds, rules
from backtest.pit import pit_facts
from domain.policy_screen import FAIL, NA, PASS, UNKNOWN, gates, max_drawdown

D3_CUTOFFS = (-0.50, -0.60, -0.70)
G1_CUTOFFS = (0.10, 0.15, 0.20)
G1_ALT_CUTOFFS = ((0.07, 0.05), (0.10, 0.07), (0.15, 0.10))  # (TTM growth, 3y CAGR)
G3_CUTOFFS = (0.05, 0.10, 0.15)
G3_ALT_CUTOFFS = (0.0, 0.01, 0.02)
G5_CUTOFFS = (1.5, 2.5, 3.5)
YIELD_CUTOFFS = (0.03, 0.04, 0.05)
PERCENTILE_CUTOFFS = (0.30, 0.50, 0.70)  # drop the worst 30% / 50% / 70% (Fama-French 30/70 breakpoints)
TOP_CUTOFFS = (0.70, 0.80)  # top 30% (French) or top quintile (definitions.md build lines)
F_CUTOFFS = (7, 8)  # Piotroski calls 8-9 high
MAGIC_CUTOFFS = (30, 50)  # names held
VIG_DROP_CUTOFFS = (0.15, 0.25)  # highest-yielding share dropped: current members / entrants
VIG_YEARS = 10
DIVIDEND_100_CUTOFFS = (100, 200)  # names held [S18]
DIVIDEND_CUTOFFS = (5, 10)  # years; 10 = Nasdaq Dividend Achievers. 25 (Aristocrats) needs pre-2000 prices

ANNUAL_COLUMNS = [
    "bm", "op_prof", "roe_msci", "f_score", "q_gpoa", "q_roe", "q_roa", "q_cfoa", "q_gmar", "q_acc",
    "roc", "ey", "de", "eps_var", "ep", "sp", "fcf_debt",
]  # fmt: skip
BETA_MONTHS, BETA_MIN_MONTHS = 60, 48
VOL_MIN_DAYS = 200
DIVIDEND_MIN_STEP = 1e-4  # ex-date yield below this is float noise in adj/close
DIVIDEND_TOLERANCE = 0.005  # a 0.5% lower annual total still counts as non-decreasing


@dataclass(frozen=True)
class Rule:
    name: str
    tier: str  # "gate" | "warning" | "context": the owner's three tiers
    cutoffs: tuple
    passes: Callable[[pd.DataFrame, object], np.ndarray]  # PASS / FAIL / UNKNOWN / N/A per row
    source: str
    score: str | None = None  # panel column (higher is better) used as a composite ranking leg
    safety: bool = False  # may be a hard floor, judged on blowup reduction


def status(values: pd.Series, ok: pd.Series) -> np.ndarray:
    """PASS/FAIL where `values` is known, UNKNOWN where it is not."""
    return np.where(values.isna(), UNKNOWN, np.where(ok, PASS, FAIL))


def _column(template: str) -> Callable:
    return lambda p, c: p[template.format(c)].to_numpy()


def _mapped(columns: dict) -> Callable:
    return lambda p, c: p[columns[c]].to_numpy()


def _at_least(column: str) -> Callable:
    return lambda p, c: status(p[column], p[column] >= c)


def _at_most(column: str) -> Callable:
    return lambda p, c: status(p[column], p[column] <= c)


def _percentile(column: str) -> Callable:
    """Pass when the name ranks above the cutoff percentile within its year."""

    def passes(p: pd.DataFrame, c: float) -> np.ndarray:
        pct = p.groupby("year")[column].rank(pct=True)
        return status(pct, pct > c)

    return passes


def _g1_alt(p: pd.DataFrame, c: tuple[float, float]) -> np.ndarray:
    growth, cagr = (status(p[k], p[k] >= v) for k, v in zip(("g1_ttm", "g1_cagr"), c))
    return np.array([rules.all_of(a, b) for a, b in zip(growth, cagr)])


def _yield(p: pd.DataFrame, c: float) -> np.ndarray:
    y = p["fcf_sbc_yield"]
    return np.where(p["fin"], NA, status(y, y >= c))


def _gross_profitability(column: str) -> Callable:
    return lambda p, c: np.where(p["fin"], NA, _percentile(column)(p, c))


def _piotroski(p: pd.DataFrame, c: int) -> np.ndarray:
    return status(p["f_score"], p["f_score"] >= c)


def _piotroski_value(p: pd.DataFrame, c: int) -> np.ndarray:
    """F >= c within the top book-to-market quintile, Piotroski's own setting."""
    cheap = p.groupby("year")["bm"].rank(pct=True) > 0.80
    both = p["f_score"].where(cheap, 0.0).where(p["bm"].notna())
    return status(both, both >= c)


def _magic(p: pd.DataFrame, c: int) -> np.ndarray:
    place = p.groupby("year")["magic"].rank(ascending=False, method="first")
    return np.where(funds.excluded(p, "finance", "utilities"), NA, status(p["magic"], place <= c))


def _dividend_growers(p: pd.DataFrame, drop: float) -> np.ndarray:
    """VIG: raised every year for 10 years, no REITs, highest yields dropped."""
    grower = p["div_raises"] >= VIG_YEARS
    yield_rank = p["div_yield"].where(grower & (p["sector"] != "real_estate")).groupby(p["year"]).rank(pct=True)
    return status(p["div_raises"], grower & (yield_rank <= 1 - drop))


def _dividend_100(p: pd.DataFrame, c: int) -> np.ndarray:
    """Top `c` of the eligible payers; 100 is the entry rank, 200 the buffer for members."""
    place = p.groupby("year")["div100"].rank(ascending=False, method="first")
    return status(p["div_paid_years"], place <= c)


IPS = "current rule (IPS v0.8 rule 9, config/policy.toml)"
REGISTRY = (
    Rule("D2_history", "gate", (4.9, 9.9), _mapped({4.9: "D2_5y", 9.9: "D2_10y"}), IPS, safety=True),
    Rule("D3_drawdown", "gate", D3_CUTOFFS, _at_least("dd10"), IPS, safety=True),
    Rule("G1_quarter_growth", "gate", G1_CUTOFFS, _column("G1@{}"), IPS, score="g1_q"),
    Rule("G1_ttm_growth", "gate", G1_ALT_CUTOFFS, _g1_alt, "stage 1 alternative", score="g1_ttm"),
    Rule("G2_profit", "gate", ("quarter", "ttm"), _mapped({"quarter": "G2_cur", "ttm": "G2_alt"}), IPS, safety=True),
    Rule("G3_sbc", "warning", G3_CUTOFFS, _column("G3@{}"), IPS, safety=True),
    Rule("G3_share_cagr", "warning", G3_ALT_CUTOFFS, _at_most("share_cagr"), "stage 1 alternative", safety=True),
    Rule("G5_debt", "warning", G5_CUTOFFS, _column("G5@{}"), IPS, safety=True),
    Rule("G4_fcf_yield", "context", YIELD_CUTOFFS, _yield, "stage 1 alternative", score="fcf_sbc_yield"),
    Rule("GP_A", "context", PERCENTILE_CUTOFFS, _gross_profitability("q_gpoa"), "Novy-Marx (2013): fiscal-year (10-K) gross profit / total assets", score="q_gpoa"),
    Rule("GP_A_ttm", "context", PERCENTILE_CUTOFFS, _gross_profitability("gp_assets"), "variant: trailing four quarters / latest-quarter assets"),
    Rule("momentum_12_1", "context", PERCENTILE_CUTOFFS, _percentile("mom"), "Jegadeesh-Titman (1993); Carhart (1997)", score="mom"),
    Rule("low_vol_12m", "context", PERCENTILE_CUTOFFS, _percentile("neg_vol"), "Blitz-van Vliet (2007)", score="neg_vol"),
    Rule("low_beta_60m", "context", PERCENTILE_CUTOFFS, _percentile("neg_beta"), "Frazzini-Pedersen (2014)", score="neg_beta"),
    Rule("dividend_streak", "context", DIVIDEND_CUTOFFS, _at_least("div_streak"), "Nasdaq Dividend Achievers", score="div_streak"),
    Rule("piotroski_F", "context", F_CUTOFFS, _piotroski, "Piotroski (2000) [H4]", score="f_score"),
    Rule("piotroski_value", "context", F_CUTOFFS, _piotroski_value, "Piotroski (2000) [H4]"),
    Rule("magic_formula", "context", MAGIC_CUTOFFS, _magic, "Greenblatt [H5][H6]", score="magic"),
    Rule("book_to_market", "context", TOP_CUTOFFS, _percentile("bm"), "Fama-French HML [S21][S22]", score="bm"),
    Rule("value_momentum", "context", TOP_CUTOFFS, _percentile("value_mom"), "Asness-Moskowitz-Pedersen (2013) [S12]"),
    Rule("op_profitability", "context", TOP_CUTOFFS, _percentile("op_prof"), "Fama-French RMW [S22]", score="op_prof"),
    Rule("qmj_profitability", "context", TOP_CUTOFFS, _percentile("qmj_prof"), "AQR QMJ, profitability leg [H1]", score="qmj_prof"),
    Rule("msci_momentum", "context", TOP_CUTOFFS, _percentile("msci_mom"), "MSCI Momentum [S9]", score="msci_mom"),
    Rule("msci_quality", "context", TOP_CUTOFFS, _percentile("msci_quality"), "MSCI Quality [S7]", score="msci_quality"),
    Rule("dividend_growers", "context", VIG_DROP_CUTOFFS, _dividend_growers, "S&P U.S. Dividend Growers, VIG [S14][S15]"),
    Rule("vanguard_momentum", "context", TOP_CUTOFFS, _percentile("vanguard_mom"), "Vanguard VFMO [S2]", score="vanguard_mom"),
    Rule("crsp_value", "context", TOP_CUTOFFS, _percentile("crsp_value"), "CRSP/Morningstar value, VTV [S23]", score="crsp_value"),
    Rule("dividend_100", "context", DIVIDEND_100_CUTOFFS, _dividend_100, "Dow Jones U.S. Dividend 100, SCHD [S18]"),
)  # fmt: skip


# --- price-only values: `adj` and `close` are one name's daily series ---


def momentum_12_1(adj: pd.Series, as_of: dt.date) -> float:
    """Total return over the 11 months ending one month before `as_of`."""
    end = pd.Timestamp(as_of)
    start, stop = adj[: end - pd.DateOffset(months=12)], adj[: end - pd.DateOffset(months=1)]
    if start.empty or (end - pd.DateOffset(months=12) - start.index[-1]).days > 10:
        return np.nan
    return float(stop.iloc[-1] / start.iloc[-1] - 1)


def volatility_12m(adj: pd.Series, as_of: dt.date) -> float:
    end = pd.Timestamp(as_of)
    r = adj[:end].pct_change()[end - pd.DateOffset(months=12) :].dropna()
    return float(r.std() * np.sqrt(252)) if len(r) >= VOL_MIN_DAYS else np.nan


def month_end_returns(adj: pd.Series | pd.DataFrame) -> pd.Series | pd.DataFrame:
    return adj.resample("ME").last().pct_change(fill_method=None)


def beta_60m(monthly: pd.Series, market: pd.Series, as_of: dt.date) -> float:
    """OLS beta of the last 60 monthly returns up to `as_of` (needs at least 48)."""
    end = pd.Timestamp(as_of)
    both = pd.concat([monthly[:end], market[:end]], axis=1).dropna().tail(BETA_MONTHS)
    if len(both) < BETA_MIN_MONTHS:
        return np.nan
    cov = np.cov(both.to_numpy().T)
    return float(cov[0, 1] / cov[1, 1])


def dividends(adj: pd.Series, close: pd.Series, as_of: dt.date) -> pd.Series:
    """Dividends per share by calendar year, implied from adj/close (close is split-adjusted);
    includes special dividends. Empty when there are no prices."""
    end = pd.Timestamp(as_of)
    both = pd.concat([adj[:end], close[:end]], axis=1, keys=["adj", "close"]).dropna()
    if both.empty:
        return pd.Series(dtype=float)
    ratio = both["adj"] / both["close"]
    step = 1 - ratio.shift(1) / ratio
    paid = (step * both["close"].shift(1)).where(step > DIVIDEND_MIN_STEP, 0.0)
    return paid.groupby(paid.index.year).sum()


def last_full_year(as_of: dt.date) -> int:
    return as_of.year if (as_of.month, as_of.day) == (12, 31) else as_of.year - 1


def dividend_streak(adj: pd.Series, close: pd.Series, as_of: dt.date, raised: bool = False) -> float:
    """Consecutive calendar years, ending at the last full year, with dividends at or above the
    year before (`raised`: strictly above). A special dividend lifts one year and breaks the next."""
    annual = dividends(adj, close, as_of)
    if annual.empty:
        return np.nan
    first = adj.dropna().index[0]
    first_full = first.year if (first.month, first.day) <= (1, 10) else first.year + 1
    factor = 1 + DIVIDEND_TOLERANCE if raised else 1 - DIVIDEND_TOLERANCE
    year, streak = last_full_year(as_of), 0
    while year - 1 >= first_full:
        now, before = annual.get(year, 0.0), annual.get(year - 1, 0.0)
        if before <= 0 or now < before * factor:
            break
        year, streak = year - 1, streak + 1
    return float(streak)


# --- SEC values ---


def _gate_variants(x, cfg: dict) -> dict:
    """G1/G3/G5 statuses at every cutoff, from the live gate code."""
    out = {}
    for code, key, cutoffs in (
        ("G1", "min_revenue_growth", G1_CUTOFFS),
        ("G3", "max_sbc_to_revenue", G3_CUTOFFS),
        ("G5", "max_net_debt_to_ebitda", G5_CUTOFFS),
    ):
        for c in cutoffs:
            variant = {**cfg, "gates": {**cfg["gates"], key: c}}
            out[f"{code}@{c}"] = next(g.result for g in gates(x, variant) if g.code == code)
    return out


def dividend_record(annual: pd.Series, year: int) -> tuple[float, float]:
    """(consecutive calendar years with a payment up to `year`, 5-year annualized DPS growth)."""
    paid = 0
    while annual.get(year - paid, 0.0) > 0:
        paid += 1
    now, then = annual.get(year, 0.0), annual.get(year - 5, 0.0)
    return float(paid), (now / then) ** (1 / 5) - 1 if then > 0 else np.nan


def sec_values(
    ticker: str,
    cik: int,
    facts: dict,
    as_of: dt.date,
    splits: list,
    sector: str | None,
    cfg: dict,
    market_cap: float,
    sic: str | None = None,
) -> dict:
    pit = pit_facts(facts, as_of)
    x, f, gaap = rules.screen_inputs(ticker, pit, cik, as_of, [], market_cap, sector, sic)
    ok = f.source.startswith("SEC")
    growth = rules.ttm_revenue_growth(gaap, f.quarter_end) if ok else None
    cagr = rules.revenue_cagr_3y(gaap, as_of) if ok else None
    dil = rules.share_cagr_3y(gaap, as_of, splits) if ok else None
    q, q0 = x.revenue_q, x.revenue_q_prior_year
    return (
        _gate_variants(x, cfg)
        | funds.annual_values(gaap, x, market_cap, as_of, splits)
        | {
            "g1_q": q / q0 - 1 if ok and q is not None and q0 and q0 > 0 else np.nan,
            "g1_ttm": np.nan if growth is None else growth,
            "g1_cagr": np.nan if cagr is None else cagr,
            "share_cagr": np.nan if dil is None else dil,
        }
    )


def add_values(
    panel: pd.DataFrame,
    px: dict[str, pd.DataFrame],
    companies: dict[str, dict],
    load_facts: Callable[[int], dict | None],
    cfg: dict,
) -> pd.DataFrame:
    """The panel plus the columns the registry reads. `companies` maps ticker to {cik, sector}:
    this is the universe seam, any source that yields those and prices can be plugged in."""
    market = month_end_returns(px["adj"]["VTI"].dropna())
    rows: dict[int, dict] = {}
    for ticker, group in panel.groupby("ticker"):
        company = companies[ticker]
        close, adj = px["close"][ticker].dropna(), px["adj"][ticker].dropna()
        s = px["splits"][ticker].fillna(0)
        splits = [(d.date().isoformat(), float(r)) for d, r in s[s > 0].items()]
        if start := cfg.get("history_start", {}).get(ticker):
            close, adj = close[close.index >= start], adj[adj.index >= start]
        monthly = month_end_returns(adj)
        facts = load_facts(company["cik"])
        for i, year in zip(group.index, group["year"]):
            as_of = dt.date(int(year), 12, 31)
            hist = adj[: pd.Timestamp(as_of)]
            dd = max_drawdown(list(zip(hist.index.to_pydatetime(), hist.tolist())))
            past_splits = [x for x in splits if x[0] <= as_of.isoformat()]
            raw = close[: pd.Timestamp(as_of)]
            annual = dividends(hist, raw, as_of)
            paid = annual.get(last_full_year(as_of), np.nan)
            paid_years, growth_5y = dividend_record(annual, last_full_year(as_of))
            mom7, alpha = funds.vanguard_momentum(hist, px["adj"]["VTI"].dropna(), as_of)
            mom6, mom12 = funds.msci_momentum(raw, as_of)
            rows[i] = sec_values(
                ticker, company["cik"], facts, as_of, past_splits, company.get("sector"), cfg,
                float(panel.at[i, "market_cap"]), company.get("sic"),
            ) | {
                "sector": company.get("sector"),
                "mom7": mom7,
                "alpha_1y": alpha,
                "div_paid_years": paid_years,
                "div_growth_5y": growth_5y,
                "mom6_risk": mom6,
                "mom12_risk": mom12,
                "div_raises": dividend_streak(hist, close, as_of, raised=True),
                "div_yield": paid / raw.iloc[-1] if len(raw) else np.nan,
                "dd10": np.nan if dd is None else dd,
                "mom": momentum_12_1(hist, as_of),
                "neg_vol": -volatility_12m(hist, as_of),
                "neg_beta": -beta_60m(monthly, market, as_of),
                "div_streak": dividend_streak(hist, close, as_of),
            }  # fmt: skip
    values = pd.DataFrame.from_dict(rows, orient="index")
    return funds.add_scores(panel.join(values.reindex(columns=values.columns.union(ANNUAL_COLUMNS))))
