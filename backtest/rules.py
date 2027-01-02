"""
Evaluate the current rules and their proposed replacements for one company at one year-end.

D1-D3, G1, G2, G3 and G5 reuse domain.policy_screen (the live rule code) on PIT inputs; only the
variants are written here. Every status is PASS / FAIL / N/A / UNKNOWN.
"""

from __future__ import annotations

import datetime as dt
from fractions import Fraction

from adapters import sec_facts as sf
from domain.policy_screen import FAIL, NA, PASS, UNKNOWN, ScreenInputs, data_checks, gates

MID = "MID"  # middle tercile: decided, but in neither cohort
MIN_HISTORY_5Y = 4.9
MIN_OPTIONAL = 2  # config/policy.toml gates.min_optional
SPLIT_TOLERANCE = 0.0015  # relative; admits GOOGL's 1.998 stock dividend, not spin-off ratios
G1_ALT_TTM_GROWTH = 0.10
G1_ALT_CAGR = 0.07
G3_ALT_MAX_SHARE_CAGR = 0.01
G4_ALT_MIN_YIELD = 0.04
ANNUAL_MAX_AGE_DAYS = 550
COST_TAGS = ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"]
# Stage 2 only (docs/preregistration.md). SEC Standard Industrial Classification code list:
# 6020-6036 commercial banks and savings institutions, 6311-6399 insurance carriers. Credit agencies
# (61xx) and insurance agents and brokers (6411) are scored normally, as config/policy.toml does.
SIC_BANKS = range(6020, 6037)
SIC_INSURERS = range(6311, 6400)


def all_of(*statuses: str) -> str:
    """Three-valued AND: any FAIL fails; otherwise every input must be a PASS to pass."""
    if FAIL in statuses:
        return FAIL
    return PASS if all(s == PASS for s in statuses) else UNKNOWN


def current_composite(r: dict) -> str:
    """D1-D3 (10y history), G1, G2, and the optional gates G3 and G5 (G6 is untestable). N/A means
    not applicable: the optional requirement is min(2, applicable gates), so both for most
    companies and none for banks/insurers."""
    optional = [r[k] for k in ("G3_cur", "G5") if r[k] != NA]
    need = min(MIN_OPTIONAL, len(optional))
    passed = optional.count(PASS)
    if passed >= need:
        opt = PASS
    else:
        opt = FAIL if passed + optional.count(UNKNOWN) < need else UNKNOWN
    return all_of(r["D1"], r["D2_10y"], r["D3"], r["G1_cur"], r["G2_cur"], opt)


def _status(ok: bool | None) -> str:
    return UNKNOWN if ok is None else PASS if ok else FAIL


def sic_industry(sic: str) -> str | None:
    code = int(sic)
    return "Banks" if code in SIC_BANKS else "Insurance" if code in SIC_INSURERS else None


def _financial_industry(gaap: dict, sector: str | None, sic: str | None = None) -> str | None:
    """Stand-in for Yahoo's industry (not point-in-time): the SEC SIC code where one is given,
    else bank/insurer by the tags it files among today's finance sector."""
    if sic:
        return sic_industry(sic)
    if sector != "finance":
        return None
    if "Deposits" in gaap:
        return "Banks"
    return "Insurance" if "PremiumsEarnedNet" in gaap else None


def _annual_pair(series: dict, as_of: dt.date, years: int = 3):
    """((value, filed) `years` fiscal years ago, latest) from annual facts, or None."""
    if not series:
        return None
    last = max(series)
    year, month = int(last[:4]), int(last[5:])
    if (as_of - dt.date(year, month, 1)).days > ANNUAL_MAX_AGE_DAYS:
        return None
    # 52/53-week filers can end in the neighbouring month
    old = next((v for k, v in series.items() if abs((year - int(k[:4])) * 12 + month - int(k[5:]) - 12 * years) <= 1), None)
    return None if old is None else (old, series[last])


def ttm_revenue_growth(gaap: dict, end: str) -> float | None:
    """TTM revenue ending at `end` over the TTM before it, from one tag when possible."""
    for tags in [[t] for t in sf.REVENUE_TAGS] + [sf.REVENUE_TAGS]:
        q = sf.quarterly(gaap, tags)
        now = sf.ttm(q)
        if not now or now[1] != end:
            continue
        before = sf.ttm({k: v for k, v in q.items() if k in sorted(q)[:-4]})
        gap = before and (dt.date.fromisoformat(end) - dt.date.fromisoformat(before[1])).days
        if before and before[0] > 0 and 350 <= gap <= 380:
            return now[0] / before[0] - 1
    return None


def revenue_cagr_3y(gaap: dict, as_of: dt.date) -> float | None:
    pair = _annual_pair(sf._annual(gaap, sf.REVENUE_TAGS), as_of)
    if not pair or pair[0][0] <= 0 or pair[1][0] <= 0:
        return None
    return (pair[1][0] / pair[0][0]) ** (1 / 3) - 1


def real_splits(splits: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Drop Yahoo's spin-off pseudo-splits (e.g. 1.281): they adjust price, not the share count."""
    near = [(d, r, float(Fraction(r).limit_denominator(10))) for d, r in splits]
    return [(d, r) for d, r, f in near if f and abs(r / f - 1) <= SPLIT_TOLERANCE]


def share_cagr_3y(gaap: dict, as_of: dt.date, splits: list[tuple[str, float]]) -> float | None:
    pair = _annual_pair(sf._annual(gaap, sf.DILUTED_SHARES_TAGS, unit="shares"), as_of)
    if not pair:
        return None
    (old, old_filed), (new, new_filed) = pair
    old *= sf.split_factor(old_filed, new_filed, real_splits(splits))
    return (new / old) ** (1 / 3) - 1 if old > 0 and new > 0 else None


def gross_profit_to_assets(gaap: dict, f: sf.Fundamentals) -> float | None:
    end = f.quarter_end
    assets = sf.instants(gaap, ["Assets"]).get(end)
    gp = sf.ttm(sf.quarterly(gaap, ["GrossProfit"]))
    if not gp or gp[1] != end:
        cost = sf.ttm(sf.first_quarterly(gaap, COST_TAGS)[0])
        gp = (f.revenue_ttm - cost[0], end) if cost and cost[1] == end and f.revenue_ttm else None
    return gp[0] / assets[0] if gp and assets and assets[0] > 0 else None


def screen_inputs(
    ticker: str,
    pit: dict,
    cik: int,
    as_of: dt.date,
    prices: list[tuple[dt.datetime, float]],
    market_cap: float,
    sector: str | None,
    sic: str | None = None,
) -> tuple[ScreenInputs, sf.Fundamentals, dict]:
    """The live screen's inputs built from PIT data, plus the extraction and raw us-gaap tags."""
    gaap = pit.get("facts", {}).get("us-gaap", {})
    f = sf.extract(ticker, cik, pit, today=as_of)
    industry = _financial_industry(gaap, sector, sic)
    x = ScreenInputs(
        ticker=ticker,
        industry=industry,
        market_cap=market_cap,
        prices=prices,
        fundamentals_source=f.source,
        fundamentals_notes=f.notes,
        **{
            k: getattr(f, k)
            for k in (
                "quarter_end", "revenue_q", "revenue_q_prior_year", "operating_income_q", "operating_income_ttm",
                "revenue_ttm", "fcf_q", "fcf_ttm", "sbc_ttm", "da_ttm", "cash_and_st_investments", "debt",
                "debt_includes_finance_leases", "operating_income_is_pretax", "interest_ttm",
            )
        },
    )  # fmt: skip
    return x, f, gaap


def evaluate(
    ticker: str,
    pit: dict,
    cik: int,
    as_of: dt.date,
    prices: list[tuple[dt.datetime, float]],
    market_cap: float,
    splits: list[tuple[str, float]],
    sector: str | None,
    cfg: dict,
    sic: str | None = None,
) -> dict:
    """Statuses of every per-name rule plus the two ranking inputs. `pit`, `prices` and `splits`
    must contain nothing after `as_of`."""
    x, f, gaap = screen_inputs(ticker, pit, cik, as_of, prices, market_cap, sector, sic)
    industry = x.industry
    data = {c.code: c.result for c in data_checks(x, cfg)[0]}
    five = {**cfg, "data": {**cfg["data"], "min_history_years": MIN_HISTORY_5Y}}
    g = {c.code: c.result for c in gates(x, cfg)}
    ok = f.source.startswith("SEC")
    fin = industry is not None

    out = {
        "D1": data["D1"],
        "D2_10y": data["D2"],
        "D2_5y": {c.code: c.result for c in data_checks(x, five)[0]}["D2"],
        "D3": data["D3"],
        "G1_cur": g["G1"],
        "G2_cur": g["G2"],
        "G3_cur": g["G3"],
        "G5": g["G5"],
    }
    growth = ttm_revenue_growth(gaap, f.quarter_end) if ok else None
    cagr = revenue_cagr_3y(gaap, as_of) if ok else None
    out["G1_alt"] = all_of(
        _status(None if growth is None else growth >= G1_ALT_TTM_GROWTH),
        _status(None if cagr is None else cagr >= G1_ALT_CAGR),
    )
    oi, fcf = f.operating_income_ttm, f.fcf_ttm
    if not ok or oi is None:
        out["G2_alt"] = UNKNOWN
    elif fin:
        out["G2_alt"] = _status(oi > 0)
    else:
        out["G2_alt"] = FAIL if oi <= 0 else _status(None if fcf is None else fcf > 0)
    dil = share_cagr_3y(gaap, as_of, splits) if ok else None
    out["G3_alt"] = _status(None if dil is None else dil <= G3_ALT_MAX_SHARE_CAGR)

    owner_yield = None
    if ok and not fin and fcf is not None and f.sbc_ttm is not None:
        owner_yield = (fcf - f.sbc_ttm) / market_cap
    out["G4_yield4"] = NA if fin else _status(None if owner_yield is None else owner_yield >= G4_ALT_MIN_YIELD)
    out["fin"] = fin
    out["fcf_sbc_yield"] = owner_yield
    out["gp_assets"] = gross_profit_to_assets(gaap, f) if ok and not fin else None
    return out


def add_cross_sectional(rows: list[dict]) -> None:
    """Rules that need the whole year's universe: yield terciles and both composites."""
    valued = sorted((r for r in rows if r["fcf_sbc_yield"] is not None), key=lambda r: r["fcf_sbc_yield"])
    third = len(valued) // 3
    for r in rows:
        r["G4_tercile"] = NA if r["fin"] else UNKNOWN
    for i, r in enumerate(valued):
        r["G4_tercile"] = FAIL if i < third else PASS if i >= len(valued) - third else MID

    for r in rows:
        r["composite_cur"] = current_composite(r)
        g5 = PASS if r["G5"] == NA else r["G5"]  # not applicable to banks/insurers
        floors = all_of(r["D1"], r["D2_5y"], r["G2_alt"], g5)
        r["floors"] = floors
        r["composite_new"] = FAIL if floors == FAIL else UNKNOWN
    ranked = [r for r in rows if r["floors"] == PASS and r["fcf_sbc_yield"] is not None]
    pct: dict[str, dict[int, float]] = {}
    for key in ("fcf_sbc_yield", "gp_assets"):
        have = sorted((r for r in ranked if r[key] is not None), key=lambda r: r[key])
        pct[key] = {id(r): (i + 0.5) / len(have) for i, r in enumerate(have)}
    for r in ranked:
        legs = [p[id(r)] for p in pct.values() if id(r) in p]
        r["rank_score"] = sum(legs) / len(legs)
        r["rank_legs"] = len(legs)
    ranked.sort(key=lambda r: r["rank_score"], reverse=True)
    for i, r in enumerate(ranked):
        r["composite_new"] = PASS if i < round(len(ranked) / 3) else FAIL
