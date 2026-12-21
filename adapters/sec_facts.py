"""
SEC EDGAR XBRL company facts (primary source for policy-screen fundamentals).

- No API key. SEC fair-access rules require a User-Agent with a real contact:
  set FINTEL_SEC_CONTACT="Name email@example.com" (env / .env / CI secret).
- Paced to stay well under SEC's 10 requests/second limit; retries with backoff.
- Disk cache (data/cache/sec_facts, gitignored) so repeat runs are cheap.

Extraction lessons encoded here (from the Dec 2026 verification work):
- Merge all revenue tags and keep the latest-filed value per period
  (stopping at the first tag gave stale years for some filers).
- Cash-flow items are reported year-to-date: quarter = YTD - prior YTD with same start.
- Capex: PaymentsToAcquirePropertyPlantAndEquipment first (Yahoo's capex for LLY
  wrongly included acquired in-process R&D).
- Foreign filers (20-F/IFRS) have no us-gaap quarterly facts -> callers must mark UNVERIFIED.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache" / "sec_facts"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
_MIN_INTERVAL = 0.15  # seconds between requests (~6.7/s, under SEC's 10/s)
_last_request = 0.0

REVENUE_TAGS = [
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",  # CRWD, VLO
    "RevenuesNetOfInterestExpense",
    "SalesRevenueNet",
]
OPERATING_INCOME_TAGS = ["OperatingIncomeLoss"]
OCF_TAGS = ["NetCashProvidedByUsedInOperatingActivities"]
CAPEX_TAGS = [
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireOtherPropertyPlantAndEquipment",  # LLY uses this since ~2023
    "PaymentsToAcquireProductiveAssets",
    "PaymentsForProceedsFromProductiveAssets",
]
SBC_TAGS = ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"]
DA_TAGS = [
    "DepreciationDepletionAndAmortization",
    "DepreciationAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
]
CASH_TAGS = [
    "CashAndCashEquivalentsAtCarryingValue",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsIncludingDisposalGroupAndDiscontinuedOperations",  # TT
]
ST_INVEST_TAGS = [
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
]
PRETAX_TAGS = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"]
DEBT_NONCURRENT_TAGS = ["LongTermDebtNoncurrent", "LongTermDebt"]
# DebtCurrent already includes the current part of long-term debt + short-term borrowings.
DEBT_CURRENT_TOTAL = "DebtCurrent"
DEBT_CURRENT_PARTS = ["LongTermDebtCurrent", "CommercialPaper", "ShortTermBorrowings"]
ALL_DEBT_TAGS = DEBT_NONCURRENT_TAGS + [DEBT_CURRENT_TOTAL] + DEBT_CURRENT_PARTS


class SecError(Exception):
    """SEC fetch/parse failure (message never contains secrets)."""


def _contact() -> str:
    ua = os.environ.get("FINTEL_SEC_CONTACT", "").strip()
    if "@" not in ua:
        raise SecError("FINTEL_SEC_CONTACT not set (needs 'Name email@example.com')")
    return ua


def _get_json(url: str, retries: int = 4) -> dict:
    global _last_request
    err: Exception | None = None
    for attempt in range(retries):
        wait = _MIN_INTERVAL - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        if attempt:
            time.sleep(2 * attempt)
        _last_request = time.monotonic()
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": _contact(), "Accept-Encoding": "identity"}
            )
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise SecError(f"SEC 404 for {url.rsplit('/', 1)[-1]}") from None
            err = e
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            err = e
    raise SecError(f"SEC request failed after {retries} tries: {type(err).__name__}")


def _cached(name: str, url: str, max_age_hours: float) -> dict:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = CACHE_DIR / name
    if p.exists() and time.time() - p.stat().st_mtime < max_age_hours * 3600:
        return json.loads(p.read_text())
    data = _get_json(url)
    p.write_text(json.dumps(data))
    return data


def ticker_to_cik(ticker: str) -> int | None:
    data = _cached("company_tickers.json", TICKERS_URL, 24 * 7)
    t = ticker.upper().replace(".", "-")
    for row in data.values():
        if row.get("ticker", "").upper() == t:
            return int(row["cik_str"])
    return None


def company_facts(cik: int, max_age_hours: float = 20) -> dict:
    return _cached(f"CIK{cik:010d}.json", FACTS_URL.format(cik=cik), max_age_hours)


# ---------------------------------------------------------------------------
# Pure extraction helpers (unit-tested with fixture JSON)
# ---------------------------------------------------------------------------


def _days(r: dict) -> int:
    return (dt.date.fromisoformat(r["end"]) - dt.date.fromisoformat(r["start"])).days


def _rows(gaap: dict, tags: list[str], unit: str = "USD") -> list[tuple[str, dict]]:
    out = []
    for t in tags:
        for r in gaap.get(t, {}).get("units", {}).get(unit, []):
            out.append((t, r))
    return out


def durations(
    gaap: dict, tags: list[str]
) -> dict[tuple[str, str], tuple[float, str, str]]:
    """(start, end) -> (value, tag, filed); latest-filed wins across all tags."""
    out: dict[tuple[str, str], tuple[float, str, str]] = {}
    for tag, r in _rows(gaap, tags):
        if "start" not in r:
            continue
        k = (r["start"], r["end"])
        if k not in out or r.get("filed", "") > out[k][2]:
            out[k] = (float(r["val"]), tag, r.get("filed", ""))
    return out


def instants(gaap: dict, tags: list[str]) -> dict[str, tuple[float, str, str]]:
    """end -> (value, tag, filed); latest-filed wins."""
    out: dict[str, tuple[float, str, str]] = {}
    for tag, r in _rows(gaap, tags):
        if "start" in r:
            continue
        k = r["end"]
        if k not in out or r.get("filed", "") > out[k][2]:
            out[k] = (float(r["val"]), tag, r.get("filed", ""))
    return out


def quarterly(gaap: dict, tags: list[str]) -> dict[str, float]:
    """Quarter end -> value. Uses direct ~3-month facts, else YTD differencing."""
    d = durations(gaap, tags)
    q: dict[str, float] = {}
    for (s, e), (v, _, _) in d.items():
        if 80 <= _days({"start": s, "end": e}) <= 100:
            q[e] = v
    # YTD differencing for ends without a direct quarter fact
    ends = {e for (_, e) in d}
    for e in ends - set(q):
        cands = [(s, v) for (s, e2), (v, _, _) in d.items() if e2 == e]
        s, v = min(cands)  # earliest start = longest YTD
        span = _days({"start": s, "end": e})
        if span > 380:
            continue
        prev = [(e2, v2) for (s2, e2), (v2, _, _) in d.items() if s2 == s and e2 < e]
        if prev:
            e_prev, v_prev = max(prev)
            if 80 <= _days({"start": e_prev, "end": e}) <= 100:
                q[e] = v - v_prev
    # Fiscal Q4 when only the full year is filed (no 9-month YTD): FY - (Q1+Q2+Q3)
    for (s, e), (v, _, _) in d.items():
        if e in q or not 350 <= _days({"start": s, "end": e}) <= 380:
            continue
        inside = [k for k in q if s < k < e]
        if len(inside) == 3:
            q[e] = v - sum(q[k] for k in inside)
    return dict(sorted(q.items()))


def ttm(q: dict[str, float]) -> tuple[float, str] | None:
    """Sum of the last 4 quarters if they are consecutive (~1 year span)."""
    ends = sorted(q)[-4:]
    if len(ends) < 4:
        return None
    span = (dt.date.fromisoformat(ends[-1]) - dt.date.fromisoformat(ends[0])).days
    if not 250 <= span <= 300:
        return None
    return sum(q[e] for e in ends), ends[-1]


def first_quarterly(
    gaap: dict, tag_groups: list[str]
) -> tuple[dict[str, float], str | None]:
    """Pick the tag whose quarters are most recent (ties: earlier in the list).

    Stops a stale tag (e.g. PANW's PP&E tag last used in 2022) from shadowing
    the tag the company files today.
    """
    best: tuple[dict[str, float], str | None] = ({}, None)
    for t in tag_groups:
        q = quarterly(gaap, [t])
        if q and (not best[0] or max(q) > max(best[0])):
            best = (q, t)
    return best


@dataclass
class Fundamentals:
    ticker: str
    cik: int | None
    source: str  # "SEC XBRL" or reason it's unavailable
    quarter_end: str | None = None
    revenue_q: float | None = None
    revenue_q_prior_year: float | None = None
    operating_income_q: float | None = None
    revenue_ttm: float | None = None
    operating_income_ttm: float | None = None
    fcf_q: float | None = None
    fcf_ttm: float | None = None
    sbc_ttm: float | None = None
    da_ttm: float | None = None
    cash_and_st_investments: float | None = None
    debt: float | None = None
    notes: list[str] = field(default_factory=list)


def extract(ticker: str, cik: int | None, facts: dict) -> Fundamentals:
    gaap = facts.get("facts", {}).get("us-gaap")
    if not gaap:
        return Fundamentals(
            ticker, cik, "UNVERIFIED: no us-gaap facts (foreign filer?)"
        )
    f = Fundamentals(ticker, cik, "SEC XBRL")
    merged = quarterly(gaap, REVENUE_TAGS)
    if not merged:
        f.source = "UNVERIFIED: no recognized quarterly revenue tag (foreign filer, bank, or unusual tag)"
        return f
    # Prefer ONE tag for both the latest and the year-ago quarter (no apples-to-oranges);
    # fall back to the merged series only if no single tag has both.
    end = max(merged)
    rev = merged
    for tag in REVENUE_TAGS:
        q = quarterly(gaap, [tag])
        if end in q and any(abs((dt.date.fromisoformat(end) - dt.date.fromisoformat(k)).days - 364) <= 10 for k in q):
            rev = q
            f.notes.append(f"revenue tag {tag}")
            break
    else:
        f.notes.append("revenue: latest and year-ago quarters come from different tags (check)")
    f.quarter_end = end
    f.revenue_q = rev[end]
    e = dt.date.fromisoformat(end)
    prior = [k for k in rev if abs((e - dt.date.fromisoformat(k)).days - 364) <= 10]
    f.revenue_q_prior_year = rev[prior[0]] if prior else None
    oi = quarterly(gaap, OPERATING_INCOME_TAGS)
    if end not in oi:
        pre = quarterly(gaap, PRETAX_TAGS)
        if end in pre:
            oi = pre
            f.notes.append("operating income = pre-tax income (no OperatingIncomeLoss tag)")
        else:
            f.notes.append("no operating income for latest quarter")
    f.operating_income_q = oi.get(end)
    t = ttm(rev)
    f.revenue_ttm = t[0] if t and t[1] == end else None
    t = ttm(oi)
    f.operating_income_ttm = t[0] if t and t[1] == end else None
    ocf = quarterly(gaap, OCF_TAGS)
    capex, capex_tag = first_quarterly(gaap, CAPEX_TAGS)
    if ocf and capex:
        fcf_q = {k: ocf[k] - capex[k] for k in ocf if k in capex}
        t = ttm(fcf_q)
        f.fcf_ttm = t[0] if t and t[1] == end else None
        f.fcf_q = fcf_q.get(end)
        f.notes.append(f"capex tag {capex_tag}")
    sbc, _ = first_quarterly(gaap, SBC_TAGS)
    t = ttm(sbc) if sbc else None
    f.sbc_ttm = t[0] if t and t[1] == end else None
    da, _ = first_quarterly(gaap, DA_TAGS)
    t = ttm(da) if da else None
    f.da_ttm = t[0] if t and t[1] == end else None
    cash = instants(gaap, CASH_TAGS)
    sti = instants(gaap, ST_INVEST_TAGS)
    if end in cash:
        f.cash_and_st_investments = cash[end][0] + (sti[end][0] if end in sti else 0.0)
    f.debt = _debt_at(gaap, end, f.notes)
    return f


def _debt_at(gaap: dict, end: str, notes: list[str]) -> float | None:
    """Total debt (excl. leases) at `end`; None if unknown.

    noncurrent + DebtCurrent if filed, else noncurrent + current parts.
    If the company has filed no debt tag for over a year, debt is assumed 0
    and the assumption is noted (e.g. after converts are retired).
    """
    noncur = next((instants(gaap, [t])[end][0] for t in DEBT_NONCURRENT_TAGS if end in instants(gaap, [t])), None)
    tot = instants(gaap, [DEBT_CURRENT_TOTAL])
    if end in tot:
        cur = tot[end][0]
    else:
        parts = [instants(gaap, [t]) for t in DEBT_CURRENT_PARTS]
        cur = sum(p[end][0] for p in parts if end in p)
    if noncur is not None or cur:
        return (noncur or 0.0) + cur
    last = max((max(instants(gaap, [t])) for t in ALL_DEBT_TAGS if instants(gaap, [t])), default=None)
    if last is None:
        notes.append("no debt ever reported; debt assumed 0")
        return 0.0
    days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(last)).days
    if days > 365:
        notes.append(f"no debt reported since {last}; debt assumed 0")
        return 0.0
    notes.append("debt unknown at quarter end")
    return None


def get_fundamentals(ticker: str) -> Fundamentals:
    try:
        cik = ticker_to_cik(ticker)
        if cik is None:
            return Fundamentals(ticker, None, "UNVERIFIED: ticker not in SEC list")
        return extract(ticker, cik, company_facts(cik))
    except SecError as e:
        return Fundamentals(ticker, None, f"UNVERIFIED: {e}")


# ---------------------------------------------------------------------------
# Frames: one request returns a fact for every filer (cheap stage-1 prefilter)
# ---------------------------------------------------------------------------

FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/{period}.json"


def latest_complete_quarter(today: dt.date | None = None, lag_days: int = 50) -> tuple[int, int]:
    """(year, quarter) of the latest calendar quarter that ended >= lag_days ago."""
    d = (today or dt.date.today()) - dt.timedelta(days=lag_days)
    q = (d.month - 1) // 3  # quarters fully completed this year as of d
    return (d.year - 1, 4) if q == 0 else (d.year, q)


def frames_revenue_growth(today: dt.date | None = None) -> tuple[dict[int, float], str]:
    """CIK -> y/y revenue growth for the latest complete calendar quarter (calendar-aligned
    approximation; fine for a prefilter, not for G1). Returns (growth, period label)."""
    y, q = latest_complete_quarter(today)
    now, prev = f"CY{y}Q{q}", f"CY{y - 1}Q{q}"
    cur: dict[int, float] = {}
    old: dict[int, float] = {}
    for tag in REVENUE_TAGS[:3]:
        for period, store in ((now, cur), (prev, old)):
            try:
                data = _cached(f"frame_{tag}_{period}.json", FRAMES_URL.format(tag=tag, period=period), 24)
            except SecError:
                continue
            for r in data.get("data", []):
                store.setdefault(int(r["cik"]), float(r["val"]))
    growth = {c: cur[c] / old[c] - 1 for c in cur if old.get(c)}
    return growth, now


def ticker_cik_map() -> dict[str, int]:
    data = _cached("company_tickers.json", TICKERS_URL, 24 * 7)
    return {row["ticker"].upper(): int(row["cik_str"]) for row in data.values()}
