"""
Personal checks from IPS rule 9: D4 overlap, D5 sector cap, G7 fit. Pure functions.

These depend on private holdings, so they run locally (scripts/personal_checks.py) and
their results are never written to the public report. Nothing here does I/O.

Portfolio dict schema (see config/portfolio.example.yaml):
  total_value, single_stock_cap_pct, min_position_pct,
  [max_stocks_per_sector=2], [correlation_limit=0.80],
  holdings: [{ticker, value, kind: stock|fund, sector (stocks)}],
  themes:   [{name, tickers: [...], [industries: [...]]}]
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
REASON_NEEDED = "REASON NEEDED"
MIN_WEEKS = 52  # fewer overlapping weekly returns than this -> D4 cannot be judged


@dataclass(frozen=True)
class Holding:
    ticker: str
    value: float
    kind: str  # "stock" | "fund"
    sector: str | None = None


@dataclass(frozen=True)
class Theme:
    name: str
    tickers: tuple[str, ...]
    industries: tuple[str, ...] = ()


@dataclass(frozen=True)
class Portfolio:
    total_value: float
    single_stock_cap_pct: float
    min_position_pct: float
    holdings: tuple[Holding, ...]
    themes: tuple[Theme, ...] = ()
    max_stocks_per_sector: int = 2
    correlation_limit: float = 0.80


@dataclass(frozen=True)
class Candidate:
    ticker: str
    sector: str | None = None
    industry: str | None = None


@dataclass
class CheckResult:
    code: str
    result: str  # PASS | FAIL | REASON NEEDED | UNKNOWN
    detail: str
    data: dict = field(default_factory=dict)


def _t(x: str) -> str:
    return x.strip().upper()


def parse_portfolio(raw: dict) -> Portfolio:
    """Validate the YAML dict. Raises ValueError naming the bad field."""

    def need(key: str) -> float:
        v = raw.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            raise ValueError(f"portfolio: '{key}' must be a positive number, got {v!r}")
        return float(v)

    total = need("total_value")
    holdings = []
    for i, h in enumerate(raw.get("holdings") or []):
        kind = h.get("kind")
        if kind not in ("stock", "fund"):
            raise ValueError(f"portfolio: holdings[{i}] kind must be 'stock' or 'fund', got {kind!r}")
        if not h.get("ticker"):
            raise ValueError(f"portfolio: holdings[{i}] has no ticker")
        value = h.get("value")
        if not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"portfolio: holdings[{i}] ({h['ticker']}) value must be >= 0")
        if kind == "stock" and not h.get("sector"):
            raise ValueError(f"portfolio: stock {h['ticker']} needs a sector (D5)")
        holdings.append(Holding(_t(h["ticker"]), float(value), kind, h.get("sector")))
    themes = tuple(
        Theme(
            str(th["name"]),
            tuple(_t(x) for x in th.get("tickers") or []),
            tuple(str(x) for x in th.get("industries") or []),
        )
        for th in raw.get("themes") or []
    )
    return Portfolio(
        total_value=total,
        single_stock_cap_pct=need("single_stock_cap_pct"),
        min_position_pct=need("min_position_pct"),
        holdings=tuple(holdings),
        themes=themes,
        max_stocks_per_sector=int(raw.get("max_stocks_per_sector", 2)),
        correlation_limit=float(raw.get("correlation_limit", 0.80)),
    )


# ---------------------------------------------------------------------------
# D4: overlap
# ---------------------------------------------------------------------------


def d4_peers(p: Portfolio, candidate: str) -> list[str]:
    """Tickers the candidate is compared against: every held stock and every held fund
    that a theme lists (theme funds). Broad index funds are not compared."""
    theme_tickers = {t for th in p.themes for t in th.tickers}
    out = []
    for h in p.holdings:
        if h.ticker == _t(candidate):
            continue
        if (h.kind == "stock" or h.ticker in theme_tickers) and h.ticker not in out:
            out.append(h.ticker)
    return out


def returns_from_prices(prices: dict[date, float]) -> dict[date, float]:
    """Simple period returns keyed by the later date, from dated prices."""
    ds = sorted(prices)
    return {b: prices[b] / prices[a] - 1 for a, b in zip(ds, ds[1:]) if prices[a]}


def correlation(a: dict[date, float], b: dict[date, float]) -> tuple[float | None, int]:
    """(Pearson correlation, n) over shared dates; None if undefined (n < 3 or zero variance)."""
    ks = sorted(set(a) & set(b))
    n = len(ks)
    if n < 3:
        return None, n
    xs, ys = [a[k] for k in ks], [b[k] for k in ks]
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None, n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy), n


def d4_overlap(
    p: Portfolio, candidate: str, weekly_returns: dict[str, dict[date, float]]
) -> CheckResult:
    """Max weekly-return correlation of the candidate with each held stock and theme fund.
    Above the limit: REASON NEEDED, naming the holding and its value."""
    c = _t(candidate)
    if c not in weekly_returns:
        return CheckResult("D4", UNKNOWN, f"no price history for {c}")
    value = {h.ticker: h.value for h in p.holdings}
    corrs: dict[str, float] = {}
    skipped: list[str] = []
    for peer in d4_peers(p, c):
        r, n = correlation(weekly_returns[c], weekly_returns.get(peer, {}))
        if r is None or n < MIN_WEEKS:
            skipped.append(peer)
        else:
            corrs[peer] = r
    if not corrs:
        return CheckResult("D4", UNKNOWN, "no holding has enough overlapping history", {"skipped": skipped})
    top = max(corrs, key=lambda k: corrs[k])
    data = {"correlations": {k: round(v, 3) for k, v in corrs.items()}, "max_with": top, "skipped": skipped}
    detail = f"max correlation {corrs[top]:.2f} with {top} (${value[top]:,.0f} held)"
    if skipped:
        detail += f"; no usable history for {', '.join(skipped)}"
    if corrs[top] > p.correlation_limit:
        return CheckResult("D4", REASON_NEEDED, detail + f" > {p.correlation_limit:.2f}", data)
    return CheckResult("D4", UNKNOWN if skipped else PASS, detail, data)


# ---------------------------------------------------------------------------
# D5: sector cap
# ---------------------------------------------------------------------------


def d5_sector_cap(p: Portfolio, c: Candidate) -> CheckResult:
    """At most `max_stocks_per_sector` single stocks per sector, holdings plus the candidate."""
    if not c.sector:
        return CheckResult("D5", UNKNOWN, f"no sector for {c.ticker}")
    sector = c.sector.strip().lower()
    held = [h.ticker for h in p.holdings if h.kind == "stock" and (h.sector or "").strip().lower() == sector]
    already = _t(c.ticker) in held
    count = len(held) + (0 if already else 1)
    data = {"sector": c.sector, "held": held, "count_with_candidate": count, "max": p.max_stocks_per_sector}
    # Sector names must use Yahoo's naming ("Technology", not "Information Technology").
    # Flag held sectors that look like a different naming scheme so a mismatch can't pass silently.
    known = {"technology", "healthcare", "financial services", "consumer cyclical", "consumer defensive",
             "industrials", "energy", "utilities", "real estate", "basic materials", "communication services"}
    odd = sorted({h.sector for h in p.holdings if h.kind == "stock" and h.sector and h.sector.strip().lower() not in known})
    if odd:
        data["warning"] = f"holding sector name(s) not in Yahoo's list, may never match: {', '.join(odd)}"
    detail = f"{count} stocks in {c.sector} incl. candidate (max {p.max_stocks_per_sector}): {', '.join(held) or 'none held'}"
    if odd:
        detail += f" (WARNING: {data['warning']})"
    return CheckResult("D5", PASS if count <= p.max_stocks_per_sector else FAIL, detail, data)


# ---------------------------------------------------------------------------
# G7: fit
# ---------------------------------------------------------------------------


def g7_fit(p: Portfolio, c: Candidate) -> CheckResult:
    """FAIL if a minimum-size add would pass the single-stock cap, or the candidate sits in a
    theme already held as its own position (listed ticker, or exact industry match)."""
    t = _t(c.ticker)
    # IPS: the whole single-stock SLEEVE is capped (15%), not each stock.
    current = sum(h.value for h in p.holdings if h.kind == "stock")
    add = p.min_position_pct / 100 * p.total_value
    cap = p.single_stock_cap_pct / 100 * p.total_value
    room = cap - current
    fits = add <= room + 1e-9
    themes = [
        th.name
        for th in p.themes
        if t in th.tickers
        or (c.industry and c.industry.strip().lower() in {i.strip().lower() for i in th.industries})
    ]
    data = {
        "stocks_held_value": current,
        "min_add": add,
        "cap_value": cap,
        "room_usd": room,
        "themes": themes,
    }
    problems = []
    if not fits:
        problems.append(f"min position ${add:,.0f} + single stocks held ${current:,.0f} exceeds the ${cap:,.0f} sleeve cap (room ${max(room, 0):,.0f})")
    if themes:
        problems.append(f"overlaps held theme: {', '.join(themes)}")
    if problems:
        return CheckResult("G7", FAIL, "; ".join(problems), data)
    return CheckResult("G7", PASS, f"min position ${add:,.0f} fits; room ${room:,.0f} left under the ${cap:,.0f} sleeve cap (stocks held ${current:,.0f})", data)
