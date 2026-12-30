"""
Policy screen (IPS v0.8 rule 9): data checks D1-D3 and entry gates G1-G6.

Pure functions over already-fetched inputs. Every check returns a result
(PASS / FAIL / N/A / UNKNOWN), the value it used, its source and as-of date.
UNKNOWN is never silently treated as PASS.

Personal checks (D4 overlap, D5 sector cap, G7 fit) depend on the private
portfolio and are not computed here.
"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "policy.toml"

PASS, FAIL, NA, UNKNOWN = "PASS", "FAIL", "N/A", "UNKNOWN"


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


@dataclass
class Check:
    code: str
    name: str
    result: str
    value: str
    source: str = ""
    as_of: str | None = None


@dataclass
class ScreenInputs:
    """Everything the screen needs for one ticker. None = not available."""

    ticker: str
    sector: str | None = None
    industry: str | None = None
    fy_ends_in_days: int | None = None  # days until the current fiscal year ends
    market_cap: float | None = None
    price: float | None = None
    prices: list[tuple[datetime, float]] = field(
        default_factory=list
    )  # daily adj close, Yahoo
    prices_check: list[tuple[datetime, float]] = field(
        default_factory=list
    )  # Tiingo cross-check
    # SEC fundamentals
    fundamentals_source: str = ""
    quarter_end: str | None = None
    revenue_q: float | None = None
    revenue_q_prior_year: float | None = None
    operating_income_q: float | None = None
    operating_income_ttm: float | None = None
    revenue_ttm: float | None = None
    fcf_q: float | None = None
    fcf_ttm: float | None = None
    sbc_ttm: float | None = None
    da_ttm: float | None = None
    cash_and_st_investments: float | None = None
    debt: float | None = None
    debt_includes_finance_leases: bool = False
    operating_income_is_pretax: bool = False  # no operating-income line: pre-tax income used
    interest_ttm: float | None = None  # TTM interest expense (added back when pre-tax is used)
    fundamentals_notes: list[str] = field(default_factory=list)
    # Estimates (Yahoo, REPORTED)
    eps_current_fy: float | None = None
    eps_growth_current_fy: float | None = None  # fraction, e.g. 0.16
    eps_next_fy: float | None = None
    eps_growth_next_fy: float | None = None
    eps_surprises: list[float] = field(
        default_factory=list
    )  # newest first, fraction; >= 0 = beat/met
    as_of: str | None = None


@dataclass
class ScreenResult:
    ticker: str
    verdict: str  # PASS | FAIL | INCOMPLETE
    reason: str
    checks: list[Check]
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# Industries whose cash flows include customer deposits / sweep balances (brokers with bank
# subsidiaries, card lenders): FCF-based G2/G3/G5 and the FCF rank metrics may not mean what they
# mean for an industrial. Flag only: whether to treat them as N/A is the owner's rule decision
# (config/policy.toml na_industry_prefixes covers only Banks/Insurance today).
FIN_FLAG_PREFIXES = ("Capital Markets", "Credit Services")
FIN_FLAG_NOTE = (
    "financial company (bank-like cash flows): FCF-based G2/G3/G5 and FCF rank metrics may not be "
    "meaningful; judge them by hand"
)

# IPS G4 is "PEG <= 1.5 AND not far above its own 5-yr average"; only the PEG half is automated.
G4_CAVEAT = "G4 checked on PEG only (vs its own 5-yr average not checked)"


def _b(x: float) -> str:
    return f"${x / 1e9:,.1f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.0f}M"


# ---------------------------------------------------------------------------
# Data checks
# ---------------------------------------------------------------------------


def history_years(prices: list[tuple[datetime, float]]) -> float:
    if not prices:
        return 0.0
    return (prices[-1][0] - prices[0][0]).days / 365.25


def _since(
    prices: list[tuple[datetime, float]], start: str
) -> list[tuple[datetime, float]]:
    """Drop prices before `start` (ISO date); tz-aware and naive datetimes both work."""
    cut = datetime.fromisoformat(start)
    return [(d, v) for d, v in prices if d.replace(tzinfo=None) >= cut]


def max_drawdown(
    prices: list[tuple[datetime, float]], years: float = 10
) -> float | None:
    if not prices:
        return None
    cutoff = prices[-1][0] - timedelta(days=round(365.25 * years))
    peak, worst = None, 0.0
    for d, v in prices:
        if d < cutoff:
            continue
        peak = v if peak is None or v > peak else peak
        worst = min(worst, v / peak - 1)
    return worst


def data_checks(x: ScreenInputs, cfg: dict) -> tuple[list[Check], list[str]]:
    c = cfg["data"]
    notes: list[str] = []
    out = []
    if x.market_cap is None:
        out.append(
            Check(
                "D1",
                "Size >= $10B",
                UNKNOWN,
                "market cap unavailable",
                "Yahoo",
                x.as_of,
            )
        )
    else:
        out.append(
            Check(
                "D1",
                "Size >= $10B",
                PASS if x.market_cap >= c["min_market_cap"] else FAIL,
                _b(x.market_cap),
                "Yahoo (REPORTED)",
                x.as_of,
            )
        )
    start = cfg.get("history_start", {}).get(x.ticker.upper())
    if start:
        x = replace(
            x,
            prices=_since(x.prices, start),
            prices_check=_since(x.prices_check, start),
        )
        notes.append(
            f"Price history starts {start}: earlier vendor data is a different security (config/policy.toml [history_start])"
        )
    yrs = history_yrs = history_years(x.prices)
    if x.prices_check:
        history_yrs = max(
            yrs, history_years(x.prices_check)
        )  # Yahoo windows can be truncated
    if not x.prices:
        out.append(
            Check(
                "D2",
                "10+ years of history",
                UNKNOWN,
                "no price history",
                "Yahoo",
                x.as_of,
            )
        )
    else:
        out.append(
            Check(
                "D2",
                "10+ years of history",
                PASS if history_yrs >= c["min_history_years"] else FAIL,
                f"{history_yrs:.1f} years",
                "Yahoo" + (" + Tiingo" if x.prices_check else ""),
                x.as_of,
            )
        )
    dd = max_drawdown(x.prices)
    if dd is None:
        out.append(
            Check(
                "D3",
                "Worst 10y drop no worse than -60%",
                UNKNOWN,
                "no price history",
                "Yahoo",
                x.as_of,
            )
        )
    else:
        src = "Yahoo (COMPUTED)"
        if x.prices_check:
            dd2 = max_drawdown(x.prices_check)
            if dd2 is not None:
                src += f"; Tiingo {100 * dd2:.1f}%"
                if abs(dd - dd2) * 100 > c["cross_check_gap_pts"]:
                    notes.append(
                        f"D3 sources disagree: Yahoo {100 * dd:.1f}% vs Tiingo {100 * dd2:.1f}%; using the worse"
                    )
                    dd = min(dd, dd2)
        out.append(
            Check(
                "D3",
                "Worst 10y drop no worse than -60%",
                PASS if dd >= c["max_drawdown_10y"] else FAIL,
                f"{100 * dd:.1f}%",
                src,
                x.as_of,
            )
        )
    return out, notes


# ---------------------------------------------------------------------------
# Gates
# ---------------------------------------------------------------------------


def gates(x: ScreenInputs, cfg: dict) -> list[Check]:
    g = cfg["gates"]
    fin = any((x.industry or "").startswith(p) for p in cfg["universe"]["na_industry_prefixes"])
    sec_ok = x.fundamentals_source.startswith("SEC")
    src = (
        f"SEC XBRL, quarter ended {x.quarter_end}"
        if sec_ok
        else (x.fundamentals_source or "no fundamentals")
    )
    out = []

    # G1 revenue growth, latest quarter y/y
    if sec_ok and x.revenue_q and x.revenue_q_prior_year:
        gr = x.revenue_q / x.revenue_q_prior_year - 1
        out.append(
            Check(
                "G1",
                "Revenue growth >= 15% y/y",
                PASS if gr >= g["min_revenue_growth"] else FAIL,
                f"{100 * gr:+.1f}% ({_b(x.revenue_q)} vs {_b(x.revenue_q_prior_year)})",
                src,
                x.quarter_end,
            )
        )
    else:
        out.append(
            Check(
                "G1",
                "Revenue growth >= 15% y/y",
                UNKNOWN,
                "latest quarter or prior-year quarter unavailable",
                src,
                x.quarter_end,
            )
        )

    # G2 positive GAAP operating income (latest quarter) and FCF (latest quarter by default)
    oi = x.operating_income_q
    use_q = g.get("g2_fcf_basis", "quarter") == "quarter"
    fcf = x.fcf_q if use_q else x.fcf_ttm
    basis = "quarter" if use_q else "TTM"
    ctx = "" if x.fcf_ttm is None or not use_q else f"; TTM FCF {_b(x.fcf_ttm)}"
    name = "Positive operating income and FCF"
    oi_label = "pre-tax income (no operating-income line)" if x.operating_income_is_pretax else "operating income"
    if not sec_ok or oi is None:
        out.append(Check("G2", name, UNKNOWN, "operating income unavailable", src, x.quarter_end))
    elif fin:
        out.append(Check("G2", name, PASS if oi > 0 else FAIL, f"pre-tax/operating income {_b(oi)}; FCF not meaningful for a bank/insurer", src, x.quarter_end))
    elif fcf is None:
        out.append(Check("G2", name, FAIL if oi <= 0 else UNKNOWN, f"{oi_label} {_b(oi)}; {basis} FCF unavailable{ctx}", src, x.quarter_end))
    else:
        out.append(Check("G2", name, PASS if oi > 0 and fcf > 0 else FAIL, f"{oi_label} {_b(oi)} (quarter); FCF {_b(fcf)} ({basis}){ctx}", src, x.quarter_end))

    # G3 SBC < 10% of revenue, or FCF - SBC >= 0
    if fin:
        out.append(
            Check(
                "G3",
                "SBC < 10% of revenue or FCF - SBC >= 0",
                NA,
                "not meaningful for a bank/insurer",
                src,
                x.quarter_end,
            )
        )
    elif x.sbc_ttm is None or not x.revenue_ttm:
        out.append(
            Check(
                "G3",
                "SBC < 10% of revenue or FCF - SBC >= 0",
                UNKNOWN,
                "TTM SBC or revenue unavailable",
                src,
                x.quarter_end,
            )
        )
    else:
        ratio = x.sbc_ttm / x.revenue_ttm
        cover = None if x.fcf_ttm is None else x.fcf_ttm - x.sbc_ttm  # TTM vs TTM
        ok = ratio < g["max_sbc_to_revenue"] or (cover is not None and cover >= 0)
        val = f"SBC {100 * ratio:.1f}% of revenue" + (
            "" if cover is None else f"; FCF - SBC {_b(cover)}"
        )
        out.append(
            Check(
                "G3",
                "SBC < 10% of revenue or FCF - SBC >= 0",
                PASS if ok else FAIL,
                val,
                src + " (TTM)",
                x.quarter_end,
            )
        )

    # G4 PEG on the fiscal year covering the next 12 months: the current FY unless it ends
    # within peg_switch_days (e.g. a December-FY company in late December), then next FY.
    use_next = x.fy_ends_in_days is not None and x.fy_ends_in_days < g["peg_switch_days"]
    eps, gr = (x.eps_next_fy, x.eps_growth_next_fy) if use_next else (x.eps_current_fy, x.eps_growth_current_fy)
    alt_eps, alt_gr = (x.eps_current_fy, x.eps_growth_current_fy) if use_next else (x.eps_next_fy, x.eps_growth_next_fy)
    label, alt_label = ("next FY", "current FY") if use_next else ("current FY", "next FY")
    name = "PEG <= 1.5"
    ysrc = "Yahoo consensus (REPORTED)"
    if not (x.price and eps and gr is not None):
        out.append(Check("G4", name, UNKNOWN, f"price or {label} EPS consensus unavailable", "Yahoo", x.as_of))
    elif eps <= 0 or gr <= 0:
        out.append(Check("G4", name, FAIL, f"{label} EPS {eps:.2f}, growth {100 * gr:+.1f}% (PEG undefined)", ysrc, x.as_of))
    else:
        pe = x.price / eps
        peg = pe / (100 * gr)
        val = f"PEG {peg:.2f} (P/E {pe:.1f} / growth {100 * gr:.1f}%, {label})"
        if alt_eps and alt_gr and alt_gr > 0 and alt_eps > 0:
            val += f"; {alt_label} PEG {(x.price / alt_eps) / (100 * alt_gr):.2f}"
        if gr > g["peg_growth_warning"]:
            val += f"; growth > {100 * g['peg_growth_warning']:.0f}%: check for a base effect"
        val += "; vs own 5-yr average NOT CHECKED"
        out.append(Check("G4", name, PASS if peg <= g["max_peg"] else FAIL, val, ysrc, x.as_of))

    # G5 net cash, or net debt / EBITDA <= cap
    if fin:
        out.append(
            Check(
                "G5",
                "Net cash or modest debt",
                NA,
                "not meaningful for a bank/insurer (use capital ratios)",
                src,
                x.quarter_end,
            )
        )
    elif x.cash_and_st_investments is None or x.debt is None:
        out.append(
            Check(
                "G5",
                "Net cash or modest debt",
                UNKNOWN,
                "cash or debt unavailable",
                src,
                x.quarter_end,
            )
        )
    else:
        net_debt = x.debt - x.cash_and_st_investments
        leases = "incl. finance leases" if x.debt_includes_finance_leases else "excl. leases"
        if net_debt <= 0:
            out.append(
                Check(
                    "G5",
                    "Net cash or modest debt",
                    PASS,
                    f"net cash {_b(-net_debt)} ({leases})",
                    src,
                    x.quarter_end,
                )
            )
        elif x.operating_income_ttm and x.operating_income_ttm > 0:
            ebitda = x.operating_income_ttm + (x.da_ttm or 0)
            basis = (
                "EBITDA" if x.da_ttm else "operating income (D&A unavailable, stricter)"
            )
            if x.operating_income_is_pretax:
                # Pre-tax income is after interest: add it back so the ratio is EBITDA-based.
                if x.interest_ttm:
                    ebitda += x.interest_ttm
                    basis += " from pre-tax income + interest"
                else:
                    basis += " from pre-tax income, interest not added back (approx, stricter)"
            lev = net_debt / ebitda
            out.append(
                Check(
                    "G5",
                    "Net cash or modest debt",
                    PASS if lev <= g["max_net_debt_to_ebitda"] else FAIL,
                    f"net debt {_b(net_debt)} = {lev:.2f}x TTM {basis} ({leases})",
                    src,
                    x.quarter_end,
                )
            )
        else:
            out.append(
                Check(
                    "G5",
                    "Net cash or modest debt",
                    FAIL,
                    f"net debt {_b(net_debt)} with no positive TTM operating income",
                    src,
                    x.quarter_end,
                )
            )

    # G6 beat/met EPS estimate in >= 6 of last 8 quarters
    s = x.eps_surprises[:8]
    beats, misses = sum(v >= 0 for v in s), sum(v < 0 for v in s)
    need = g["min_beats_of_8"]
    if beats >= need:
        res = PASS
    elif misses > 8 - need:
        res = FAIL
    else:
        res = UNKNOWN
    out.append(
        Check(
            "G6",
            "Beat/met EPS in >= 6 of last 8 quarters",
            res,
            f"{beats} beats, {misses} misses in {len(s)} quarters",
            "Yahoo earnings history (REPORTED)",
            x.as_of,
        )
    )
    return out


def verdict(checks: list[Check], cfg: dict) -> tuple[str, str]:
    by = {c.code: c.result for c in checks}
    g = cfg["gates"]
    data_fail = [k for k in ("D1", "D2", "D3") if by.get(k) == FAIL]
    if data_fail:
        return FAIL, f"fails data check {', '.join(data_fail)}"
    req_fail = [k for k in g["required"] if by.get(k) == FAIL]
    if req_fail:
        return FAIL, f"fails required gate {', '.join(req_fail)}"
    opt_pass = sum(by.get(k) == PASS for k in g["optional"])
    opt_open = sum(by.get(k) == UNKNOWN for k in g["optional"])
    opt_na = sum(by.get(k) == NA for k in g["optional"])
    unknown = [k for k in ("D1", "D2", "D3", *g["required"]) if by.get(k) == UNKNOWN]
    if (
        opt_na
        and opt_pass + opt_open + opt_na >= g["min_optional"] > opt_pass + opt_open
    ):
        # e.g. banks: G3/G5 don't apply, so the rule can't be scored mechanically
        return (
            "INCOMPLETE",
            f"{opt_na} optional gate(s) not meaningful for this sector; judge manually",
        )
    if opt_pass + opt_open < g["min_optional"]:
        return (
            FAIL,
            f"only {opt_pass} of {', '.join(g['optional'])} pass (needs {g['min_optional']})",
        )
    if unknown or opt_pass < g["min_optional"]:
        missing = unknown + (
            [f"{g['min_optional'] - opt_pass} more of {'/'.join(g['optional'])}"]
            if opt_pass < g["min_optional"]
            else []
        )
        return "INCOMPLETE", f"can't decide: {', '.join(missing)} unknown"
    return PASS, f"passes D1-D3 and G1-G6; {G4_CAVEAT} (personal checks D4, D5, G7 run locally)"


def screen(x: ScreenInputs, cfg: dict | None = None) -> ScreenResult:
    cfg = cfg or load_config()
    d, notes = data_checks(x, cfg)
    checks = d + gates(x, cfg)
    v, why = verdict(checks, cfg)
    fin_flag = [FIN_FLAG_NOTE] if (x.industry or "").startswith(FIN_FLAG_PREFIXES) else []
    return ScreenResult(x.ticker, v, why, checks, fin_flag + notes + list(x.fundamentals_notes))
