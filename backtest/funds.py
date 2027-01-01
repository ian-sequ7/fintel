"""
Published fund and academic rules testable from SEC annual facts and prices.

Definitions and sources: a definitions document compiled 2026-12-31, kept outside the repository;
the [..] tags below are its source ids. Builds follow its proposed
simplifications: one universe, long-only, equal weight, point-in-time inputs, rebalanced yearly.
They are not the published long-short or cap-weighted factors, and no source there shows which
rules the best funds actually use.

Every departure from a published definition is marked "Proxy".

Not built: full QMJ [H1] (the Ohlson score needs CPI, growth needs 6+ years of filings; only its
profitability leg is here); the CRSP investability screens [S23] (they need daily volume and float
shares, neither of which is cached, and the $15M size floor cannot bind above the $10B floor).
Minimum-volatility optimizers are proprietary.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from adapters import sec_facts as sf
from backtest import rules

NAN = float("nan")
YEARS_BACK = 6  # fiscal years kept: MSCI earnings variability needs five growth rates
WINSOR = (0.05, 0.95)  # MSCI Quality [S7]
Z_CLIP = 3.0  # MSCI Momentum [S9]
DIV100_YEARS = 10  # consecutive years of payments [S18]

# --- evidence: (definition grade, published-performance note) from definitions.md ---

HAIRCUT = "no rule-specific study in that file; McLean-Pontiff average decay after publication is 58% [H7]"
OWN = ("owner's rule or stage 1 variant", "not covered by definitions.md")
EVIDENCE = {
    "D2_history": OWN,
    "D3_drawdown": OWN,
    "G1_quarter_growth": OWN,
    "G1_ttm_growth": OWN,
    "G2_profit": OWN,
    "G3_sbc": OWN,
    "G3_share_cagr": OWN,
    "G5_debt": OWN,
    "G4_fcf_yield": OWN,
    "GP_A_ttm": ("variant of GP_A: trailing four quarters over latest assets", "not studied; see GP_A"),
    "GP_A": (
        "DOC [S25], fiscal-year",
        "HXZ replicates GP/assets, fails with lagged assets; a replication, not post-publication [H9]",
    ),
    "momentum_12_1": ("DOC [S12]", "HXZ replicates; continued in the 1990s; crashed 2009 [H9][H10][H11]"),
    "low_vol_12m": ("EXCERPT [S19]", "HXZ: no significant raw spread for total volatility [H9]"),
    "low_beta_60m": (
        "DOC [H2]; long-only 60m beta is a simplification",
        "BAB construction disputed [H12]; no raw spread [H9]",
    ),
    "dividend_streak": ("UNVERIFIED (not a rule in that file)", HAIRCUT),
    "piotroski_F": ("DOC [H4]", "HXZ: annual F fails (all stocks); quarterly F replicates [H9]"),
    "piotroski_value": ("DOC [H4]", "2004-2015: no high-low spread in the high B/M quintile (student thesis) [H13]"),
    "magic_formula": (
        "screener DOC [H5]; ratio formulas EXCERPT [H6]",
        "UNVERIFIED: conflicting secondary summaries [H14]",
    ),
    "book_to_market": ("DOC [S21][S22]", "HXZ replicates book-to-market; not post-publication [H9]"),
    "value_momentum": ("DOC [S12]", "UNVERIFIED for the combination; parts replicate [H9]"),
    "op_profitability": ("DOC [S22]", "HXZ: operating profitability fails [H9]"),
    "qmj_profitability": ("DOC [H1]; one leg of QMJ only", "UNVERIFIED: none found; " + HAIRCUT),
    "msci_momentum": ("DOC [S9]", "UNVERIFIED: none found; " + HAIRCUT),
    "msci_quality": ("DOC [S7]", "UNVERIFIED: none found; " + HAIRCUT),
    "vanguard_momentum": ("DOC [S2]; weights and frequency UNVERIFIED (not disclosed)", HAIRCUT),
    "crsp_value": ("DOC [S23]; forward earnings omitted", "UNVERIFIED for the composite; " + HAIRCUT),
    "dividend_growers": ("EXCERPT [S14]", "UNVERIFIED: none found; " + HAIRCUT),
    "dividend_100": ("EXCERPT [S18]; 5-year growth formula UNVERIFIED", "UNVERIFIED: none found; " + HAIRCUT),
}

# --- annual SEC facts, aligned on fiscal year ends ---


def _series(gaap: dict, tags: list[str], instant: bool = False, unit: str = "USD") -> dict:
    """First tag wins per fiscal year, later tags only fill gaps."""
    out: dict = {}
    for tag in tags:
        for k, v in sf._annual(gaap, [tag], instant=instant, unit=unit).items():
            out.setdefault(k, v)
    return out


def _back(series: dict, end: str, years: int) -> tuple[float, str] | None:
    """(value, filed) for the fiscal year `years` before the one ending in `end` ("YYYY-MM")."""
    target = (int(end[:4]) - years) * 12 + int(end[5:])
    for k, v in series.items():
        if abs(int(k[:4]) * 12 + int(k[5:]) - target) <= 1:  # 52/53-week filers
            return v
    return None


def _history(series: dict, end: str) -> list[float]:
    """Latest fiscal year first; NaN where not filed."""
    return [hit[0] if (hit := _back(series, end, i)) else NAN for i in range(YEARS_BACK)]


def _div(a: float, b: float) -> float:
    return a / b if b > 0 else NAN


def _or0(v: float) -> float:
    return 0.0 if np.isnan(v) else v


def annual_values(gaap: dict, x, market_cap: float, as_of: dt.date, splits: list) -> dict:
    """The per-name inputs of every fund rule; NaN where a fact is missing. `gaap` must be PIT."""
    income = _series(gaap, ["NetIncomeLoss", "ProfitLoss"])
    if not income:
        return {}
    end = max(income)
    if (as_of - dt.date(int(end[:4]), int(end[5:]), 1)).days > rules.ANNUAL_MAX_AGE_DAYS:
        return {}

    def flow(tags: list[str]) -> list[float]:
        return _history(_series(gaap, tags), end)

    def stock(tags: list[str]) -> list[float]:
        return _history(_series(gaap, tags, instant=True), end)

    ni, rev = flow(["NetIncomeLoss", "ProfitLoss"]), flow(sf.REVENUE_TAGS)
    cost, gross = flow(rules.COST_TAGS), flow(["GrossProfit"])
    gp = [g if not np.isnan(g) else r - c for g, r, c in zip(gross, rev, cost)]
    cfo, dep = flow(sf.OCF_TAGS), flow(sf.DA_TAGS)
    capex = _history(sf._annual_capex(gaap), end)
    selling, admin = flow(["SellingAndMarketingExpense"]), flow(["GeneralAndAdministrativeExpense"])
    sga = [
        t if not np.isnan(t) else s + a
        for t, s, a in zip(flow(["SellingGeneralAndAdministrativeExpense"]), selling, admin)
    ]
    interest = flow(sf.INTEREST_TAGS)
    assets = stock(["Assets"])
    # Proxy: some filers tag only equity including noncontrolling interest
    equity = stock(["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    act, lct = stock(["AssetsCurrent"]), stock(["LiabilitiesCurrent"])
    ltd = stock([*sf.DEBT_NONCURRENT_TAGS, "LongTermDebt"])
    cash = stock(sf.CASH_TAGS)
    # DebtCurrent is all current debt. Without it: current maturities plus short-term borrowings,
    # where commercial paper is usually part of the borrowings line, so the larger of the two.
    total_current, maturities = stock(["DebtCurrent"]), stock(["LongTermDebtCurrent"])
    borrowings, paper = stock(["ShortTermBorrowings"]), stock(["CommercialPaper"])
    short_debt = [
        t if not np.isnan(t) else _or0(m) + max(_or0(b), _or0(c))
        for t, m, b, c in zip(total_current, maturities, borrowings, paper)
    ]
    # cash and short-term investments (Compustat CHE)
    liquid = [c + _or0(s) for c, s in zip(cash, stock(sf.ST_INVEST_TAGS))]
    ppe = stock(["PropertyPlantAndEquipmentNet"])
    preferred, minority = stock(["PreferredStockValue"]), stock(["MinorityInterest"])
    deferred = stock(["DeferredTaxLiabilitiesNoncurrent", "DeferredIncomeTaxLiabilitiesNet"])
    tax_payable = stock(["AccruedIncomeTaxesCurrent", "TaxesPayableCurrent"])
    shares = _series(gaap, sf.DILUTED_SHARES_TAGS, unit="shares")

    real = rules.real_splits(splits)
    latest = _back(shares, end, 0)

    def adjusted_shares(i: int) -> float:
        """Share count `i` years back on the latest filing's split basis."""
        hit = _back(shares, end, i)
        return hit[0] * sf.split_factor(hit[1], latest[1], real) if hit and latest else NAN

    book = equity[0] + _or0(deferred[0]) - _or0(preferred[0])  # Fama-French [S22]
    out = {
        "bm": book / market_cap if book > 0 else NAN,
        # RMW [S22]. Proxy: untagged interest counts as zero.
        "op_prof": _div(gp[0] - _or0(interest[0]) - sga[0], book + _or0(minority[0])),
        "roe_msci": _div(ni[0], equity[0]),
        # CRSP value [S23]. Proxy: latest fiscal year, not the last four quarters
        "ep": ni[0] / market_cap,
        "sp": rev[0] / market_cap,
    }
    # Dow Jones Dividend 100 [S18]: free cash flow / total debt, zero debt first
    if x.fcf_ttm is not None and x.debt is not None:
        out["fcf_debt"] = x.fcf_ttm / x.debt if x.debt > 0 else np.inf

    # Piotroski (2000) [H4]. Proxy: untagged long-term debt is zero; "no equity issued" means the
    # split-adjusted diluted share count did not rise.
    roa = [_div(ni[i], assets[i + 1]) for i in range(2)]
    lever = [_div(_or0(ltd[i]), (assets[i] + assets[i + 1]) / 2) for i in range(2)]
    current = [_div(act[i], lct[i]) for i in range(2)]
    margin = [_div(gp[i], rev[i]) for i in range(2)]
    turnover = [_div(rev[i], assets[i + 1]) for i in range(2)]
    cfo_a = _div(cfo[0], assets[1])
    issued = (adjusted_shares(0), adjusted_shares(1))
    signals = [
        (roa[0], 0, roa[0] > 0), (cfo_a, 0, cfo_a > 0), (roa[0], roa[1], roa[0] > roa[1]),
        (cfo_a, roa[0], cfo_a > roa[0]), (lever[0], lever[1], lever[0] < lever[1]),
        (current[0], current[1], current[0] > current[1]), (issued[0], issued[1], issued[0] <= issued[1]),
        (margin[0], margin[1], margin[0] > margin[1]), (turnover[0], turnover[1], turnover[0] > turnover[1]),
    ]  # fmt: skip
    known = all(not (np.isnan(a) or np.isnan(b)) for a, b, _ in signals)
    out["f_score"] = float(sum(ok for *_, ok in signals)) if known else NAN

    # QMJ profitability [H1]. Proxy: missing current debt and tax payable are zero.
    wc = [act[i] - lct[i] - liquid[i] + short_debt[i] + _or0(tax_payable[i]) for i in range(2)]
    change = wc[0] - wc[1]
    out |= {
        "q_gpoa": _div(gp[0], assets[0]),
        "q_roe": _div(ni[0], book),
        "q_roa": _div(ni[0], assets[0]),
        "q_cfoa": _div(ni[0] + dep[0] - change - capex[0], assets[0]),
        "q_gmar": _div(gp[0], rev[0]),
        "q_acc": _div(dep[0] - change, assets[0]),
    }

    # Magic Formula [H5][H6]. Proxy: working capital excludes cash, short-term investments and
    # current debt and is floored at zero; enterprise value adds tagged preferred and minority;
    # Greenblatt's unpublished accounting adjustments are not applied.
    ebit = x.operating_income_ttm
    if ebit is not None and not x.operating_income_is_pretax:
        capital = max(act[0] - liquid[0] - (lct[0] - short_debt[0]), 0.0) + ppe[0]
        out["roc"] = _div(ebit, capital)
        if x.debt is not None and x.cash_and_st_investments is not None:
            claims = x.debt + _or0(preferred[0]) + _or0(minority[0])
            out["ey"] = _div(ebit, market_cap + claims - x.cash_and_st_investments)

    # MSCI Quality [S7]. Proxy: latest-quarter debt; EPS is net income / diluted shares.
    out["de"] = _div(x.debt, equity[0]) if x.debt is not None else NAN
    eps = [_div(ni[i], adjusted_shares(i)) for i in range(YEARS_BACK)]
    growth = [eps[i] / abs(eps[i + 1]) - (1 if eps[i + 1] > 0 else -1) for i in range(5) if eps[i + 1] != 0]
    growth = [g for g in growth if not np.isnan(g)]
    out["eps_var"] = float(np.std(growth, ddof=1)) if len(growth) >= 4 else NAN
    return out


# --- price values ---


def msci_momentum(close: pd.Series, as_of: dt.date) -> tuple[float, float]:
    """(6-1, 12-1) month price returns over 3-year weekly volatility [S9]. Proxy: rf = 0."""
    end = pd.Timestamp(as_of)
    weekly = close[end - pd.DateOffset(years=3) : end].resample("W").last().pct_change(fill_method=None).dropna()
    if len(weekly) < 100:
        return NAN, NAN
    sigma = float(weekly.std() * np.sqrt(52))
    at = lambda months: close[: end - pd.DateOffset(months=months)]  # noqa: E731
    out = []
    for months in (7, 13):
        old = at(months)
        fresh = not old.empty and (end - pd.DateOffset(months=months) - old.index[-1]).days <= 10
        out.append((at(1).iloc[-1] / old.iloc[-1] - 1) / sigma if fresh and sigma > 0 else NAN)
    return float(out[0]), float(out[1])


def vanguard_momentum(adj: pd.Series, market: pd.Series, as_of: dt.date) -> tuple[float, float]:
    """(7-1 month total return, 1-year daily regression intercept on the market) [S2]; the third
    signal, 12-1, is factors.momentum_12_1. Proxy: VTI stands in for the regional benchmark."""
    end = pd.Timestamp(as_of)
    start = end - pd.DateOffset(months=7)
    old, last = adj[:start], adj[: end - pd.DateOffset(months=1)]
    r7 = float(last.iloc[-1] / old.iloc[-1] - 1) if not old.empty and (start - old.index[-1]).days <= 10 else NAN
    window = slice(end - pd.DateOffset(years=1), end)
    both = pd.concat([adj[:end].pct_change()[window], market[:end].pct_change()[window]], axis=1).dropna()
    if len(both) < 200:
        return r7, NAN
    beta, alpha = np.polyfit(both.iloc[:, 1], both.iloc[:, 0], 1)
    return r7, float(alpha)


# --- cross-sectional scores (within one year only; higher is better) ---


def _by_year(panel: pd.DataFrame, values: pd.Series, how: str) -> pd.Series:
    return values.groupby(panel["year"]).transform(how)


def _rank(panel: pd.DataFrame, values: pd.Series) -> pd.Series:
    """Percentile rank within the year, 0-1."""
    return values.groupby(panel["year"]).rank(pct=True)


def _z(panel: pd.DataFrame, values: pd.Series, winsor: bool = False) -> pd.Series:
    if winsor:
        g = values.groupby(panel["year"])
        values = values.clip(g.transform("quantile", WINSOR[0]), g.transform("quantile", WINSOR[1]))
    return (values - _by_year(panel, values, "mean")) / _by_year(panel, values, "std")


def excluded(panel: pd.DataFrame, *sectors: str) -> pd.Series:
    """Banks/insurers (by filed tags) plus today's sector labels, which cover only part of the
    universe."""
    return panel["fin"] | panel["sector"].isin(sectors)


def add_scores(panel: pd.DataFrame) -> pd.DataFrame:
    p = panel
    qmj = pd.concat([_z(p, _rank(p, p[c])) for c in ("q_gpoa", "q_roe", "q_roa", "q_cfoa", "q_gmar", "q_acc")], axis=1)
    magic = ~excluded(p, "finance", "utilities") & p["roc"].notna() & p["ey"].notna()
    ranks = _rank(p, p["roc"].where(magic)) + _rank(p, p["ey"].where(magic))
    quality = pd.concat([_z(p, p["roe_msci"], True), -_z(p, p["de"], True), -_z(p, p["eps_var"], True)], axis=1)
    z6, z12 = _z(p, p["mom6_risk"]), _z(p, p["mom12_risk"])
    mom = (0.5 * z6 + 0.5 * z12).fillna(z6)
    # CRSP value [S23]; forward E/P omitted, so E/P is the historical one. Negative book is zero.
    book = p["bm"].fillna(0).where(p["ep"].notna())
    z_ep, z_bp = _z(p, p["ep"], True), _z(p, book, True)
    z_sp, z_dp = _z(p, p["sp"], True), _z(p, p["div_yield"], True)
    value = 2 / 3 * (2 / 3 * z_ep + 1 / 3 * z_bp) + 1 / 3 * (2 / 3 * z_sp + 1 / 3 * z_dp)
    # Vanguard momentum [S2]. Proxy: the three signals weigh equally.
    vanguard = (_z(p, p["mom"]) + _z(p, p["mom7"]) + _z(p, p["alpha_1y"])) / 3
    # Dividend 100 [S18]. Proxy: no liquidity floor (no volume data) and no sector cap.
    payer = (p["div_paid_years"] >= DIV100_YEARS) & (p["sector"] != "real_estate")
    payer &= _rank(p, p["div_yield"].where(payer)) > 0.5
    legs = pd.concat(
        [_rank(p, p[c].where(payer)) for c in ("fcf_debt", "roe_msci", "div_yield", "div_growth_5y")], axis=1
    )
    return p.assign(
        crsp_value=value,
        vanguard_mom=vanguard,
        div100=legs.mean(axis=1, skipna=False),
        qmj_prof=qmj.mean(axis=1, skipna=False),
        magic=ranks,
        value_mom=0.5 * _rank(p, p["bm"]) + 0.5 * _rank(p, p["mom"]),
        # ROE and D/E required; missing variability averages the other two [S7]
        msci_quality=quality.mean(axis=1).where(p["roe_msci"].notna() & p["de"].notna()),
        msci_mom=_z(p, mom).clip(-Z_CLIP, Z_CLIP),
    )
