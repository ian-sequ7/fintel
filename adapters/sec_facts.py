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
import http.client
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
# Plain OCF first; the continuing-operations variant is what ITT (and others) file today.
# first_quarterly() picks whichever has the most recent quarter, so a stale
# ContinuingOperations fact (APH 2023, PANW 2012) never shadows the plain tag.
OCF_TAGS = [
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
]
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
# Combined cash + short-term investments line (APH files it); used only when no cash tag resolves.
CASH_AND_ST_TOTAL_TAGS = ["CashCashEquivalentsAndShortTermInvestments"]
ST_INVEST_TAGS = [
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
]
# Current debt securities (NVDA tags its marketable securities this way), after the usual tags.
ST_INVEST_TAGS.append("DebtSecuritiesCurrent")
# Marketable-securities tags that may include noncurrent holdings or cash equivalents (NVDA's
# AvailableForSaleSecuritiesDebtSecurities 36.2B vs 24.4B current). Never added to cash: when one is
# filed but no current tag resolves, the row is flagged instead (KLAC: net debt conservative).
ST_INVEST_SIGNAL_TAGS = ["MarketableSecurities", "AvailableForSaleSecuritiesDebtSecurities"]
PRETAX_TAGS = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"]
# Interest added back to pre-tax income so EBITDA is comparable when no operating-income line exists.
INTEREST_TAGS = ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense"]

# --- Debt (G5). Resolved from mutually exclusive tag combinations, never a union of tags:
# many filers report the same debt under several tags (OMC NotesPayable and LongTermNotesPayable;
# SCHW LTDACLO and LTDACLO-IncludingCurrentMaturities), so summing them double-counts.
# 1) filed totals
DEBT_TOTAL_TAGS = [
    "DebtAndCapitalLeaseObligations",  # all debt incl. short-term borrowings (HPE, NRG, MPC)
]
LTD_TOTAL_INCL_CURRENT_TAGS = [
    "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",  # APH; excludes CP/STB
]
# 2) noncurrent + current pairs; each noncurrent tag's own-family current tag is tried first
DEBT_NONCURRENT_TAGS = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"]
_FAMILY_CURRENT = {
    "LongTermDebtNoncurrent": "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligations": "LongTermDebtAndCapitalLeaseObligationsCurrent",
}
# DebtCurrent is, by definition, all current debt (current LTD + short-term borrowings).
DEBT_CURRENT_TOTAL = "DebtCurrent"
SHORT_TERM_EXTRA_TAGS = ["CommercialPaper", "ShortTermBorrowings"]
# 3) LongTermDebt already INCLUDES current maturities (us-gaap definition): never add
#    LongTermDebtCurrent on top of it.
LTD_INCL_CURRENT = "LongTermDebt"
# 4) notes / convertibles when none of the above is filed (PANW, NET converts; OMC notes)
# (noncurrent tag, current tags tried in order)
NOTES_PAIRS: list[tuple[str, tuple[str, ...]]] = [
    ("ConvertibleDebtNoncurrent", ("ConvertibleDebtCurrent",)),
    ("ConvertibleNotesPayable", ("ConvertibleNotesPayableCurrent",)),
    ("ConvertibleLongTermNotesPayable", ("ConvertibleNotesPayableCurrent",)),
    ("LongTermNotesPayable", ("NotesPayableCurrent",)),
    ("LongTermNotesAndLoans", ("NotesAndLoansPayableCurrent", "NotesPayableCurrent")),  # ORCL
    ("SeniorNotes", ("SeniorNotesCurrent",)),
]
NOTES_TOTAL_TAGS = ["NotesPayable", "SeniorNotes", "UnsecuredDebt"]
_LEASE_INCLUSIVE = {
    "DebtAndCapitalLeaseObligations",
    "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
    "LongTermDebtAndCapitalLeaseObligations",
}
# Every debt-like tag: if any has a recent fact but no combination resolves, debt is UNKNOWN
# (never silently 0).
ALL_DEBT_TAGS = sorted(
    set(DEBT_TOTAL_TAGS)
    | set(LTD_TOTAL_INCL_CURRENT_TAGS)
    | set(DEBT_NONCURRENT_TAGS)
    | set(_FAMILY_CURRENT.values())
    | {DEBT_CURRENT_TOTAL, LTD_INCL_CURRENT}
    | set(SHORT_TERM_EXTRA_TAGS)
    | {nc for nc, _ in NOTES_PAIRS}
    | {c for _, cs in NOTES_PAIRS for c in cs}
    | set(NOTES_TOTAL_TAGS)
    | {"OtherLongTermDebtNoncurrent", "DebtLongtermAndShorttermCombinedAmount"}
)
DEBT_RECENT_DAYS = 400
# Annual long-term debt for the rank's ROIC proxy and the statements table (unchanged basis).
ANNUAL_LTD_TAGS = ["LongTermDebtNoncurrent", "LongTermDebt"]


class SecError(Exception):
    """SEC fetch/parse failure (message never contains secrets)."""


def _contact() -> str:
    ua = os.environ.get("FINTEL_SEC_CONTACT", "").strip()
    if "@" not in ua:
        raise SecError("FINTEL_SEC_CONTACT not set (needs 'Name email@example.com')")
    return ua


def _get_bytes(url: str, retries: int = 4, max_bytes: int | None = None) -> bytes:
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
                return r.read(max_bytes) if max_bytes else r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise SecError(f"SEC 404 for {url.rsplit('/', 1)[-1]}") from None
            err = e
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            # OSError/HTTPException: ConnectionResetError or IncompleteRead raised during r.read()
            # used to escape SecError and kill the ticker's whole screen row.
            err = e
    raise SecError(f"SEC request failed after {retries} tries: {type(err).__name__}")


def get_text(url: str, max_bytes: int | None = None) -> str:
    """Paced, retried GET returning decoded text (optionally only the first max_bytes)."""
    return _get_bytes(url, max_bytes=max_bytes).decode("utf-8", errors="replace")


def _get_json(url: str, retries: int = 4) -> dict:
    for attempt in range(2):  # a truncated body is retried once, as before the refactor
        try:
            return json.loads(_get_bytes(url, retries).decode("utf-8"))
        except json.JSONDecodeError:
            if attempt:
                raise SecError(f"SEC returned invalid JSON for {url.rsplit('/', 1)[-1]}") from None
    raise AssertionError("unreachable")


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
    gaap: dict, tags: list[str], unit: str = "USD"
) -> dict[tuple[str, str], tuple[float, str, str]]:
    """(start, end) -> (value, tag, filed); latest-filed wins across all tags."""
    out: dict[tuple[str, str], tuple[float, str, str]] = {}
    for tag, r in _rows(gaap, tags, unit):
        if "start" not in r:
            continue
        k = (r["start"], r["end"])
        if k not in out or r.get("filed", "") > out[k][2]:
            out[k] = (float(r["val"]), tag, r.get("filed", ""))
    return out


def instants(gaap: dict, tags: list[str], unit: str = "USD") -> dict[str, tuple[float, str, str]]:
    """end -> (value, tag, filed); latest-filed wins."""
    out: dict[str, tuple[float, str, str]] = {}
    for tag, r in _rows(gaap, tags, unit):
        if "start" in r:
            continue
        k = r["end"]
        if k not in out or r.get("filed", "") > out[k][2]:
            out[k] = (float(r["val"]), tag, r.get("filed", ""))
    return out


def quarterly(gaap: dict, tags: list[str], unit: str = "USD") -> dict[str, float]:
    """Quarter end -> value. Uses direct ~3-month facts, else YTD differencing."""
    d = durations(gaap, tags, unit)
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
    gaap: dict, tag_groups: list[str], unit: str = "USD"
) -> tuple[dict[str, float], str | None]:
    """Pick the tag whose quarters are most recent (ties: earlier in the list).

    Stops a stale tag (e.g. PANW's PP&E tag last used in 2022) from shadowing
    the tag the company files today.
    """
    best: tuple[dict[str, float], str | None] = ({}, None)
    for t in tag_groups:
        q = quarterly(gaap, [t], unit)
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
    debt_includes_finance_leases: bool = False
    operating_income_is_pretax: bool = False  # no OperatingIncomeLoss line; pre-tax income used
    interest_ttm: float | None = None  # only set when operating income is pre-tax income
    notes: list[str] = field(default_factory=list)


# Tags nearly every 10-Q/10-K carries: their newest period is the newest period the company filed.
FRESHNESS_TAGS = ["Assets", "NetIncomeLoss", "ProfitLoss", "StockholdersEquity", "NetCashProvidedByUsedInOperatingActivities"]
PERIODIC_FORMS = ("10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT")
STALE_QUARTER_GAP_DAYS = 45  # revenue quarter this far behind the newest filed period = tag changed
STALE_QUARTER_MAX_AGE_DAYS = 200  # fallback: a non-accelerated filer's latest quarter can be ~180 days old


def _newest_filed_period(gaap: dict) -> str | None:
    ends = [r["end"] for _, r in _rows(gaap, FRESHNESS_TAGS) if r.get("form") in PERIODIC_FORMS and "end" in r]
    return max(ends, default=None)


def _stale_quarter_reason(gaap: dict, end: str, today: dt.date) -> str | None:
    newest = _newest_filed_period(gaap)
    if newest and (dt.date.fromisoformat(newest) - dt.date.fromisoformat(end)).days > STALE_QUARTER_GAP_DAYS:
        return f"latest SEC revenue quarter {end} is older than the newest filed period {newest} (revenue tag changed?)"
    if (today - dt.date.fromisoformat(end)).days > STALE_QUARTER_MAX_AGE_DAYS:
        return f"latest SEC quarter {end} is more than {STALE_QUARTER_MAX_AGE_DAYS} days old"
    return None


def extract(ticker: str, cik: int | None, facts: dict, today: dt.date | None = None) -> Fundamentals:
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
    stale = _stale_quarter_reason(gaap, end, today or dt.date.today())
    if stale:
        # G1/G2/G3/G5 must not be scored on an old quarter (APA 2021, BNY 2018, DUK Q1 vs a Q3 10-Q).
        f.source = f"UNVERIFIED: {stale}"
        f.notes.append(stale)
        return f
    f.revenue_q = rev[end]
    e = dt.date.fromisoformat(end)
    prior = [k for k in rev if abs((e - dt.date.fromisoformat(k)).days - 364) <= 10]
    f.revenue_q_prior_year = rev[prior[0]] if prior else None
    oi = quarterly(gaap, OPERATING_INCOME_TAGS)
    if end not in oi:
        pre = quarterly(gaap, PRETAX_TAGS)
        if end in pre:
            oi = pre
            f.operating_income_is_pretax = True
            f.notes.append("operating income = pre-tax income (no OperatingIncomeLoss tag)")
            interest, _ = first_quarterly(gaap, INTEREST_TAGS)
            ti = ttm(interest) if interest else None
            f.interest_ttm = ti[0] if ti and ti[1] == end else None
        else:
            f.notes.append("no operating income for latest quarter")
    f.operating_income_q = oi.get(end)
    t = ttm(rev)
    f.revenue_ttm = t[0] if t and t[1] == end else None
    t = ttm(oi)
    f.operating_income_ttm = t[0] if t and t[1] == end else None
    ocf, ocf_tag = first_quarterly(gaap, OCF_TAGS)
    if ocf_tag and ocf_tag != OCF_TAGS[0]:
        f.notes.append(f"OCF tag {ocf_tag}")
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
    f.cash_and_st_investments = _cash_at(gaap, end, f.notes)
    f.debt, debt_tag = _resolve_debt(gaap, end, f.notes)
    f.debt_includes_finance_leases = debt_tag in _LEASE_INCLUSIVE
    return f


def _at(gaap: dict, tag: str, end: str) -> float | None:
    v = instants(gaap, [tag]).get(end)
    return v[0] if v else None


def _cash_at(gaap: dict, end: str, notes: list[str]) -> float | None:
    """Cash + short-term investments at `end`; None if no cash figure is filed."""
    cash = next((v for t in CASH_TAGS if (v := _at(gaap, t, end)) is not None), None)
    if cash is None:
        total = next((v for t in CASH_AND_ST_TOTAL_TAGS if (v := _at(gaap, t, end)) is not None), None)
        if total is not None:
            notes.append("cash = CashCashEquivalentsAndShortTermInvestments")
        return total
    sti = next((v for t in ST_INVEST_TAGS if (v := _at(gaap, t, end)) is not None), None)
    if sti is None and any(
        ins and _within(max(ins), end, DEBT_RECENT_DAYS)
        for ins in (instants(gaap, [t]) for t in ST_INVEST_TAGS + ST_INVEST_SIGNAL_TAGS)
    ):
        notes.append("marketable securities not captured at quarter end; net debt may be overstated")
    return cash + (sti or 0.0)


def _within(day: str, end: str, days: int) -> bool:
    return 0 <= (dt.date.fromisoformat(end) - dt.date.fromisoformat(day)).days <= days


def _current_debt(gaap: dict, end: str, noncur_tag: str, noncur: float) -> float:
    """Current debt to pair with `noncur_tag`.

    DebtCurrent is all current debt by definition, so it wins when it is at least the family's own
    current tag (HPE). Some filers put only current LTD in DebtCurrent and the full line, CP included,
    in LTDACLOCurrent (PH); then the family tag is used. CommercialPaper/ShortTermBorrowings are added
    to a family tag unless LongTermDebt shows they are already inside it, or they equal it (one line
    tagged twice).

    DebtLongtermAndShorttermCombinedAmount is not used as a total or a cap: in the Dec 2026 cache it is
    not the balance-sheet debt (AVGO 58.8 vs 57.2 LongTermDebt; VLO 8.6 vs 11.0 debt and finance
    leases; SMCI 4.0 vs 4.7 ConvertibleLongTermNotesPayable), so it can be neither.
    """
    fam_tag = _FAMILY_CURRENT[noncur_tag]
    fam = _at(gaap, fam_tag, end)
    if fam is None and fam_tag != "LongTermDebtCurrent":
        fam = _at(gaap, "LongTermDebtCurrent", end)
    dc = _at(gaap, DEBT_CURRENT_TOTAL, end)
    if dc is not None and (fam is None or dc >= fam):
        return dc
    fam = fam or 0.0
    # A CP/STB fact equal to the family line is the same balance-sheet line tagged twice
    # (ICE "Short-term debt" 2,959 = LongTermDebtCurrent 2,959; DVN, LITE), not extra debt.
    extras = sum(
        v for t in SHORT_TERM_EXTRA_TAGS
        if (v := _at(gaap, t, end)) is not None and not (fam and abs(v - fam) <= 0.001 * fam)
    )
    ltd = _at(gaap, LTD_INCL_CURRENT, end)
    if extras and ltd is not None:
        cur_ltd = ltd - noncur  # current maturities implied by LongTermDebt
        if abs((fam - cur_ltd) - extras) <= 0.05 * extras:
            return fam  # family line already includes CP/STB (PH "notes payable and current LTD")
    return fam + extras


def _resolve_debt(gaap: dict, end: str, notes: list[str]) -> tuple[float | None, str | None]:
    """Total debt at `end` and the tag it rests on; (None, None) if unknown.

    Order (first that has a fact at `end` wins, combinations never overlap):
      1. DebtAndCapitalLeaseObligations (all debt), or LTDACLO-IncludingCurrentMaturities + CP/STB
      2. noncurrent (LongTermDebtNoncurrent | LTDACLO) + current (see _current_debt)
      3. LongTermDebt (already includes current maturities) + CP, + DebtCurrent beyond LongTermDebtCurrent
      4. convertible / notes pairs, then notes totals, + CP/STB
    Debt is assumed 0 only when NO debt-like tag has a fact within ~400 days of `end`.
    """
    extras = sum(v for t in SHORT_TERM_EXTRA_TAGS if (v := _at(gaap, t, end)) is not None)
    # Steps 1 and 2 can both resolve; the larger wins, because some filers put only the noncurrent
    # figure under a "total" tag (CEG: DebtAndCapitalLeaseObligations == LongTermDebtNoncurrent).
    cands: list[tuple[float, str]] = []
    for t in DEBT_TOTAL_TAGS:
        if (v := _at(gaap, t, end)) is not None:
            cands.append((v, t))
            break
    else:
        for t in LTD_TOTAL_INCL_CURRENT_TAGS:
            if (v := _at(gaap, t, end)) is not None:
                cands.append((v + extras, t))
                break
    for t in DEBT_NONCURRENT_TAGS:
        if (v := _at(gaap, t, end)) is not None:
            cands.append((v + _current_debt(gaap, end, t, v), t))
            break
    if cands:
        return max(cands, key=lambda c: c[0])
    if (ltd := _at(gaap, LTD_INCL_CURRENT, end)) is not None:
        dc, ltdc = _at(gaap, DEBT_CURRENT_TOTAL, end), _at(gaap, "LongTermDebtCurrent", end)
        if dc is not None:
            short = max(0.0, dc - (ltdc or 0.0)) if ltdc is not None else 0.0
            if ltdc is None:
                notes.append("debt = LongTermDebt (DebtCurrent not added: overlap unknown)")
        else:
            short = extras
        return ltd + short, LTD_INCL_CURRENT
    for nc_tag, c_tags in NOTES_PAIRS:
        nc = _at(gaap, nc_tag, end)
        c_tag = next((t for t in c_tags if _at(gaap, t, end) is not None), None)
        c = _at(gaap, c_tag, end) if c_tag else None
        if nc is None and (c is None or _live_debt_dates(gaap, end, [nc_tag])):
            # A current-only fact while the noncurrent tag is still live would drop the long-term
            # notes (ORCL: NotesPayableCurrent at quarter end, LongTermNotesPayable only at FY end).
            continue
        notes.append(f"debt from {nc_tag}" + (f" + {c_tag}" if c_tag else ""))
        return (nc or 0.0) + (c or 0.0) + extras, nc_tag
    for t in NOTES_TOTAL_TAGS:
        if (v := _at(gaap, t, end)) is not None:
            notes.append(f"debt from {t}")
            return v + extras, t
    # Current-only debt (WDC: noncurrent went to 0, the rest is due within a year).
    cur_only = next(
        (v for t in (DEBT_CURRENT_TOTAL, "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent")
         if (v := _at(gaap, t, end)) is not None),
        None,
    )
    noncur_last = [
        ins[max(k for k in ins if k <= end)][0]
        for t in DEBT_NONCURRENT_TAGS
        if (ins := instants(gaap, [t])) and any(k <= end for k in ins)
    ]
    if cur_only is not None and all(v == 0 for v in noncur_last):
        notes.append("debt = current portion only (noncurrent debt last reported as 0)")
        return cur_only + (extras if cur_only == _at(gaap, "LongTermDebtCurrent", end) else 0.0), None
    # A tag counts as live debt only if its latest fact (up to `end`) is nonzero: a trailing 0
    # means the debt was retired (MNST, SHOP after its converts matured).
    live = _live_debt_dates(gaap, end, ALL_DEBT_TAGS)
    if extras:
        # Only short-term borrowings filed, but long-term debt may sit under an unknown tag.
        others = _live_debt_dates(gaap, end, [t for t in ALL_DEBT_TAGS if t not in SHORT_TERM_EXTRA_TAGS])
        if any(_within(k, end, DEBT_RECENT_DAYS) for k in others):
            notes.append("debt unknown at quarter end (only short-term borrowings filed)")
            return None, None
        return extras, "ShortTermBorrowings"
    if not live:
        ever = any(instants(gaap, [t]) for t in ALL_DEBT_TAGS)
        notes.append("latest debt facts are 0; debt assumed 0" if ever else "no debt ever reported; debt assumed 0")
        return 0.0, None
    last = max(live)
    if not _within(last, end, DEBT_RECENT_DAYS):
        notes.append(f"no debt reported since {last}; debt assumed 0")
        return 0.0, None
    notes.append("debt unknown at quarter end")
    return None, None


def _live_debt_dates(gaap: dict, end: str, tags: list[str]) -> list[str]:
    out = []
    for t in tags:
        ins = {k: v for k, v in instants(gaap, [t]).items() if k <= end}
        if ins and ins[max(ins)][0] != 0:
            out.append(max(ins))
    return out


def _debt_at(gaap: dict, end: str, notes: list[str]) -> float | None:
    """Total debt at `end` (see _resolve_debt); kept for callers that need only the value."""
    return _resolve_debt(gaap, end, notes)[0]


def get_fundamentals(ticker: str) -> Fundamentals:
    try:
        cik = ticker_to_cik(ticker)
        if cik is None:
            return Fundamentals(ticker, None, "UNVERIFIED: ticker not in SEC list")
        return extract(ticker, cik, company_facts(cik))
    except SecError as e:
        return Fundamentals(ticker, None, f"UNVERIFIED: {e}")


# ---------------------------------------------------------------------------
# Inputs of the context-only growth flags (domain/growth_flags.py)
# ---------------------------------------------------------------------------

ACQUISITION_TAG = "PaymentsToAcquireBusinessesNetOfCashAcquired"


@dataclass
class GrowthInputs:
    source: str  # "SEC XBRL" or reason it's unavailable
    quarter_end: str | None = None
    prior_end: str | None = None  # same quarter a year earlier
    revenue_q: float | None = None
    revenue_q_prior_year: float | None = None
    revenue_ttm_prior: float | None = None
    goodwill: float | None = None
    goodwill_prior: float | None = None
    assets: float | None = None
    assets_prior: float | None = None
    acquisitions_ttm: float | None = None  # None when the full 12 months cannot be established
    acquisitions_floor: float | None = None  # filed payments inside those 12 months (lower bound)
    opm_ttm: float | None = None
    opm_prior_max: float | None = None
    opm_prior_max_year: str | None = None  # fiscal period end "YYYY-MM"
    opm_prior_years: int = 0


def _year_earlier(ends: list[str], end: str) -> str | None:
    e = dt.date.fromisoformat(end)
    return next((k for k in ends if abs((e - dt.date.fromisoformat(k)).days - 364) <= 10), None)


def _trailing_cash_flow(gaap: dict, tag: str, end: str) -> tuple[float | None, float | None]:
    """(trailing 12 months to `end`, lower bound) of a year-to-date cash-flow tag.

    Filers omit this tag in periods without a payment, so the total is known only from a full-year
    fact ending at `end`, or YTD + last fiscal year - prior-year YTD. The lower bound sums the
    non-overlapping facts lying inside the window.
    """
    d = {k: v for k, (v, _, _) in durations(gaap, [tag]).items()}
    if not d:
        return None, None
    e = dt.date.fromisoformat(end)

    def offset(day: str) -> int:
        return (e - dt.date.fromisoformat(day)).days

    total = None
    ytd = sorted(s for s, e2 in d if e2 == end)  # earliest start = longest
    if ytd:
        start = ytd[0]
        span = _days({"start": start, "end": end})
        if 350 <= span <= 380:
            total = d[start, end]
        else:
            fy = [v for (s, e2), v in d.items()
                  if 350 <= _days({"start": s, "end": e2}) <= 380
                  and 0 <= (dt.date.fromisoformat(start) - dt.date.fromisoformat(e2)).days <= 10]
            prior = [v for (s, e2), v in d.items()
                     if abs(offset(e2) - 364) <= 10 and abs(_days({"start": s, "end": e2}) - span) <= 10]
            if fy and prior:
                total = d[start, end] + fy[0] - prior[0]
    floor, taken = 0.0, []
    inside = [(s, e2) for s, e2 in d if 0 <= offset(e2) and offset(s) <= 375]
    for s, e2 in sorted(inside, key=lambda k: _days({"start": k[0], "end": k[1]}), reverse=True):
        if all(e2 <= a or s >= b for a, b in taken):
            taken.append((s, e2))
            floor += d[s, e2]
    return total, floor if taken else None


def growth_inputs(ticker: str, cik: int, facts: dict, today: dt.date | None = None) -> GrowthInputs:
    """Latest-quarter balance sheet, acquisition spend and margin history. Missing stays None."""
    f = extract(ticker, cik, facts, today)
    end = f.quarter_end
    if f.source != "SEC XBRL" or end is None:
        return GrowthInputs(f.source)
    gaap = facts["facts"]["us-gaap"]
    g = GrowthInputs(f.source, quarter_end=end, revenue_q=f.revenue_q, revenue_q_prior_year=f.revenue_q_prior_year)

    assets = instants(gaap, ["Assets"])
    goodwill = instants(gaap, ["Goodwill"])
    g.prior_end = _year_earlier(list(assets), end)
    g.assets = assets[end][0] if end in assets else None
    g.goodwill = goodwill[end][0] if end in goodwill else None
    if g.prior_end:
        g.assets_prior = assets[g.prior_end][0]
        g.goodwill_prior = goodwill[g.prior_end][0] if g.prior_end in goodwill else None

    rev = quarterly(gaap, REVENUE_TAGS)
    prior_q = _year_earlier(list(rev), end)
    if prior_q:
        t = ttm({k: v for k, v in rev.items() if k <= prior_q})
        g.revenue_ttm_prior = t[0] if t and t[1] == prior_q else None
    g.acquisitions_ttm, g.acquisitions_floor = _trailing_cash_flow(gaap, ACQUISITION_TAG, end)

    if f.operating_income_ttm is not None and f.revenue_ttm and f.revenue_ttm > 0:
        g.opm_ttm = f.operating_income_ttm / f.revenue_ttm
    oi = _annual(gaap, PRETAX_TAGS if f.operating_income_is_pretax else OPERATING_INCOME_TAGS)
    annual_rev = _annual(gaap, REVENUE_TAGS)
    # "Prior" fiscal years ended before the trailing 12 months began.
    cutoff = (dt.date.fromisoformat(end) - dt.timedelta(days=355)).isoformat()[:7]
    margins = {
        y: oi[y][0] / annual_rev[y][0]
        for y in oi
        if y <= cutoff and y in annual_rev and annual_rev[y][0] > 0
    }
    g.opm_prior_years = len(margins)
    if margins:
        g.opm_prior_max_year = max(margins, key=margins.__getitem__)
        g.opm_prior_max = margins[g.opm_prior_max_year]
    return g


def get_growth_inputs(ticker: str) -> GrowthInputs:
    """Raises SecError on a fetch failure; predecessor CIKs are merged like the annual metrics."""
    cik = ticker_to_cik(ticker)
    if cik is None:
        return GrowthInputs("UNVERIFIED: ticker not in SEC list")
    facts = merge_company_facts(*[company_facts(c) for c in [cik, *PREDECESSOR_CIKS.get(cik, [])]])
    return growth_inputs(ticker, cik, facts)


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
    return {
        row["ticker"].upper().replace(".", "-"): int(row["cik_str"]) for row in data.values()
    }


# ---------------------------------------------------------------------------
# Annual (10-K) metrics for the long-term rank (domain/longterm_rank.py)
# ---------------------------------------------------------------------------

EQUITY_TAGS = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]
NET_INCOME_TAGS = ["NetIncomeLoss", "ProfitLoss"]
DILUTED_SHARES_TAGS = ["WeightedAverageNumberOfDilutedSharesOutstanding"]
AFTER_TAX_FACTOR = 0.79  # ROIC proxy = operating income x 0.79 / (equity + long-term debt)
# CIKs whose pre-merger filer history must be merged in (BlackRock re-registered in 2024).
# XOM and SYY re-registered under new holding-company CIKs in 2026; the new CIKs carry only
# 10-Qs (XOM) or nothing (SYY), so every 10-K lives under the old CIK (34088 Exxon, 96021 Sysco).
PREDECESSOR_CIKS = {2012383: [1364742], 2115436: [34088], 2134688: [96021]}
# Annual reports: US 10-K (and transition 10-KT), foreign 20-F, Canadian 40-F, plus amendments.
ANNUAL_FORMS = ("10-K", "10-K/A", "10-KT", "20-F", "20-F/A", "40-F", "40-F/A")

# (value, filed) per fiscal period key "YYYY-MM"
AnnualSeries = dict[str, tuple[float, str]]


def _annual(
    gaap: dict,
    tags: list[str],
    instant: bool = False,
    unit: str = "USD",
    forms: tuple[str, ...] = ANNUAL_FORMS,
) -> AnnualSeries:
    """Annual-report facts only (10-K, 20-F, 40-F and amendments). Flows must span
    350-380 days (covers 52/53-week years). Latest filed wins across all tags, except that
    an amendment is used only for periods no original filing reports."""
    out: AnnualSeries = {}
    amended: set[str] = set()
    for _, r in _rows(gaap, tags, unit):
        if r.get("form") not in forms:
            continue
        if instant:
            if "start" in r:
                continue
        elif "start" not in r or not 350 <= _days(r) <= 380:
            continue
        k = r["end"][:7]
        filed = r.get("filed", "")
        is_amendment = r["form"].endswith("/A")
        if is_amendment and k in out and k not in amended:
            continue
        if k in amended and not is_amendment:
            del out[k]
            amended.discard(k)
        if is_amendment:
            amended.add(k)
        if k not in out or filed > out[k][1]:
            out[k] = (float(r["val"]), filed)
    return dict(sorted(out.items()))


def _annual_capex(gaap: dict) -> AnnualSeries:
    """Capex per fiscal year. The tag filed most recently is preferred; older tags
    only fill years it lacks (LLY moved to ...OtherPropertyPlantAndEquipment)."""
    per_tag = [(t, _annual(gaap, [t])) for t in CAPEX_TAGS]
    per_tag = [(t, s) for t, s in per_tag if s]
    per_tag.sort(key=lambda ts: max(ts[1]), reverse=True)  # stable: list order breaks ties
    out: AnnualSeries = {}
    for _, s in per_tag:
        for k, v in s.items():
            out.setdefault(k, v)
    return dict(sorted(out.items()))


def merge_taxonomy(taxonomy: str, *facts: dict) -> dict:
    """Concatenate one taxonomy's rows from several companyfacts payloads (predecessor CIKs)."""
    merged: dict = {}
    for f in facts:
        for tag, body in f.get("facts", {}).get(taxonomy, {}).items():
            units = merged.setdefault(tag, {"units": {}})["units"]
            for unit, rows in body.get("units", {}).items():
                units.setdefault(unit, []).extend(rows)
    return merged


def merge_gaap(*facts: dict) -> dict:
    """Concatenate us-gaap rows from several companyfacts payloads (predecessor CIKs)."""
    return merge_taxonomy("us-gaap", *facts)


def merge_company_facts(*facts: dict) -> dict:
    """One companyfacts payload from a CIK and its predecessors: us-gaap and ifrs-full rows
    concatenated, every other taxonomy (dei: share counts) from the first payload."""
    if len(facts) == 1:
        return facts[0]
    out = dict(facts[0].get("facts", {}))
    for taxonomy in ("us-gaap", "ifrs-full"):
        merged = merge_taxonomy(taxonomy, *facts)
        if merged:
            out[taxonomy] = merged
    return {**facts[0], "facts": out}


def split_factor(old_filed: str, new_filed: str, splits: list[tuple[str, float]]) -> float:
    """Product of split ratios dated in (old_filed, new_filed]: converts a share count
    reported before those splits to the post-split basis of the later filing."""
    f = 1.0
    for d, ratio in splits:
        if old_filed < d <= new_filed:
            f *= ratio
    return f


def _shares_change_pct(
    shares: AnnualSeries, years_back: int, splits: list[tuple[str, float]]
) -> float | None:
    keys = sorted(shares)
    if len(keys) <= years_back:
        return None
    (new, new_f), (old, old_f) = shares[keys[-1]], shares[keys[-1 - years_back]]
    old *= split_factor(old_f, new_f, splits)
    return round(100 * (new / old - 1), 1) if old else None


def annual_metrics(
    gaap: dict, splits: list[tuple[str, float]] | None = None
) -> tuple[dict[str, float | int | None], list[str]]:
    """Fundamental inputs of the long-term rank from 10-K facts, as (metrics, notes).

    Mirrors the Dec 2026 reference script: last 9 fiscal years of revenue anchor every
    average; ROIC proxy uses the latest equity, long-term debt and operating income.
    `splits` = [(ISO date, ratio)] so a 4-year share-count change survives a stock split
    that happened after the old year was last filed (companyfacts is not restated that far back).
    """
    notes: list[str] = []
    rev = dict(list(_annual(gaap, REVENUE_TAGS).items())[-9:])
    metrics: dict[str, float | int | None] = {
        k: None
        for k in (
            "rev_cagr_5y_%", "rev_decline_yrs", "opm_avg_%", "opm_min_%", "fcf_margin_avg_%",
            "fcf_conversion", "roic_proxy_%", "shares_chg_4y_%",
        )
    }  # fmt: skip
    if len(rev) < 2:
        notes.append("fewer than 2 annual revenue periods")
        return metrics, notes
    ys = list(rev)
    r = [rev[y][0] for y in ys]
    n = len(r)
    first = r[-6] if n >= 6 else r[0]
    span = 5 if n >= 6 else n - 1
    if first > 0 and r[-1] > 0:
        metrics["rev_cagr_5y_%"] = round(100 * ((r[-1] / first) ** (1 / span) - 1), 1)
    metrics["rev_decline_yrs"] = sum(1 for a, b in zip(r, r[1:]) if a and b / a - 1 < 0)

    oi = _annual(gaap, OPERATING_INCOME_TAGS)
    pre = _annual(gaap, PRETAX_TAGS)
    if any(y not in oi for y in ys) and pre:
        filled = [y for y in ys if y not in oi and y in pre]
        if filled:
            notes.append(f"operating income = pre-tax income for {len(filled)} year(s)")
        oi = {**{y: pre[y] for y in filled}, **oi}
        oi = dict(sorted(oi.items()))
    opm = [oi[y][0] / rev[y][0] for y in ys if y in oi]
    if opm:
        metrics["opm_avg_%"] = round(100 * sum(opm) / len(opm), 1)
        metrics["opm_min_%"] = round(100 * min(opm), 1)

    ocf, capex, ni = _annual(gaap, OCF_TAGS), _annual_capex(gaap), _annual(gaap, NET_INCOME_TAGS)
    fcf = {y: ocf[y][0] - capex.get(y, (0.0, ""))[0] for y in ys if y in ocf}
    if fcf:
        metrics["fcf_margin_avg_%"] = round(100 * sum(fcf[y] / rev[y][0] for y in fcf) / len(fcf), 1)
        ni_sum = sum(ni[y][0] for y in fcf if y in ni)
        metrics["fcf_conversion"] = round(sum(fcf.values()) / ni_sum, 2) if ni_sum > 0 else 0.0
        missing = [y for y in fcf if y not in capex]
        if missing:
            notes.append(f"no capex fact for {len(missing)} year(s); treated as 0")

    equity = _annual(gaap, EQUITY_TAGS, instant=True)
    debt = _annual(gaap, ANNUAL_LTD_TAGS, instant=True)
    if equity and oi:
        cap = list(equity.values())[-1][0] + (list(debt.values())[-1][0] if debt else 0.0)
        if cap > 0:
            metrics["roic_proxy_%"] = round(100 * list(oi.values())[-1][0] * AFTER_TAX_FACTOR / cap, 1)
    shares = _annual(gaap, DILUTED_SHARES_TAGS, unit="shares")
    metrics["shares_chg_4y_%"] = _shares_change_pct(shares, 4, splits or [])
    if metrics["shares_chg_4y_%"] is None:
        notes.append("fewer than 5 annual diluted-share counts")
    notes.append(f"fiscal years {ys[0]}..{ys[-1]} ({n})")
    return metrics, notes


def get_annual_metrics(
    ticker: str, splits: list[tuple[str, float]] | None = None
) -> tuple[dict[str, float | int | None], list[str], str]:
    """(metrics, notes, source). Foreign filers (no us-gaap) return source 'UNVERIFIED: ...'."""
    try:
        cik = ticker_to_cik(ticker)
        if cik is None:
            return {}, [], "UNVERIFIED: ticker not in SEC list"
        facts = [company_facts(c) for c in [cik, *PREDECESSOR_CIKS.get(cik, [])]]
    except SecError as e:
        return {}, [], f"UNVERIFIED: {e}"
    gaap = merge_gaap(*facts)
    if not gaap:
        return {}, [], "UNVERIFIED: no us-gaap facts (foreign filer?)"
    metrics, notes = annual_metrics(gaap, splits)
    if metrics["rev_cagr_5y_%"] is None and metrics["opm_avg_%"] is None:
        return metrics, notes, "UNVERIFIED: no 10-K annual facts (foreign filer?)"
    return metrics, notes, "SEC XBRL 10-K"


# ---------------------------------------------------------------------------
# Financial statements for the stock page (shard `financials`)
# ---------------------------------------------------------------------------

# Extra revenue tags for the statements page only (REVENUE_TAGS also feeds the screen's growth
# maths, which stays unchanged). _pick uses one tag per line, so extras never mix with the main tags.
STATEMENT_REVENUE_TAGS = [*REVENUE_TAGS, "SalesRevenueGoodsNet", "RegulatedAndUnregulatedOperatingRevenue"]
STATEMENT_FLOW_LINES: dict[str, tuple[list[str], str]] = {
    "revenue": (STATEMENT_REVENUE_TAGS, "USD"),
    "grossProfit": (["GrossProfit"], "USD"),
    "operatingIncome": (OPERATING_INCOME_TAGS, "USD"),
    # Shown in place of operating income when a filer has no OperatingIncomeLoss line (LLY, KLAC,
    # ETN): G2/G5 already use this fallback, the table labels it as pre-tax income.
    "preTaxIncome": (PRETAX_TAGS, "USD"),
    "netIncome": (NET_INCOME_TAGS, "USD"),
    "epsDiluted": (["EarningsPerShareDiluted"], "USD/shares"),
    "ocf": (OCF_TAGS, "USD"),
    "capex": (CAPEX_TAGS, "USD"),
    "sbc": (SBC_TAGS, "USD"),
}
STATEMENT_INSTANT_LINES: dict[str, list[str]] = {
    "cash": CASH_TAGS,
    "totalAssets": ["Assets"],
    "totalLiabilities": ["Liabilities"],
    "equity": EQUITY_TAGS,
    "debt": ANNUAL_LTD_TAGS,
}
ANNUAL_PERIODS = 10
QUARTERLY_PERIODS = 12


def _clean(v: float, unit: str) -> float | int:
    return round(v, 4) if "/" in unit else int(round(v))


def _pick(series_by_tag: list[tuple[str, dict]]) -> tuple[dict, str | None]:
    """One tag per line: the tag whose newest period is latest (ties: earlier in the list).
    Stops a retired tag from shadowing the one the company files today, and never mixes tags."""
    best: tuple[dict, str | None] = ({}, None)
    for tag, s in series_by_tag:
        if s and (not best[0] or max(s) > max(best[0])):
            best = (s, tag)
    return best


def _assemble(
    lines: dict[str, dict], tags: dict[str, str | None], units: dict[str, str], n: int
) -> dict:
    periods = sorted({k for s in lines.values() for k in s})[-n:]
    out_lines = {
        name: [None if k not in s else _clean(s[k], units.get(name, "USD")) for k in periods]
        for name, s in lines.items()
    }
    if "ocf" in lines and "capex" in lines:  # fcf is derived: only where both exist
        out_lines["fcf"] = [
            None if o is None or c is None else o - c
            for o, c in zip(out_lines["ocf"], out_lines["capex"], strict=True)
        ]
        tags["fcf"] = "ocf - capex"
    return {"periods": periods, "lines": out_lines, "tags": {k: v for k, v in tags.items() if v}}

# Per-share facts are restated for splits only by filings made after the split, so a period that
# only appears in older filings stays on the old basis. Splits are detected from periods that two
# filings report with a split-like ratio, then older rows are rescaled to the newest basis.
_SPLIT_RATIOS = sorted(
    {float(k) for k in range(2, 51)} | {1.5, 2.5, 3.5} | {1 / k for k in range(2, 51)} | {2 / 3, 0.4, 2 / 7}
)


def _split_ratio(old: float, new: float) -> float | None:
    """old/new when it matches a split ratio (EPS rounds to cents, so allow rounding slack)."""
    if old == 0 or new == 0 or (old > 0) != (new > 0):
        return None
    for k in _SPLIT_RATIOS:
        if abs(old - k * new) <= max(0.01 * abs(old), 0.005 * (k + 1)):
            return k
    return None


def split_adjust_rows(rows: list[dict]) -> list[dict]:
    """Rows of one per-share tag rescaled onto the basis of the newest filing.

    A split needs two or more periods agreeing on (ratio, filing window) so one restated
    period cannot rescale the history.
    """
    by_period: dict[tuple[str, str], dict[str, float]] = {}
    for r in rows:
        if "start" in r and r.get("filed"):
            by_period.setdefault((r["start"], r["end"]), {})[r["filed"]] = float(r["val"])
    pairs: list[tuple[str, str, float]] = []  # (old filed, next filed, ratio)
    for vals in by_period.values():
        filed = sorted(vals)
        for a, b in zip(filed, filed[1:]):
            k = _split_ratio(vals[a], vals[b])
            if k is not None:
                pairs.append((a, b, k))
    events: list[tuple[str, float]] = []  # (rows filed <= date are pre-split, ratio)
    for k in sorted({k for _, _, k in pairs}):
        grp = sorted(p for p in pairs if p[2] == k)
        cluster = [grp[0]]
        for p in grp[1:] + [None]:
            if p is not None and p[0] < min(c[1] for c in cluster):
                cluster.append(p)
                continue
            if len(cluster) >= 2:
                events.append((max(c[0] for c in cluster), k))
            cluster = [p] if p is not None else []
    if not events:
        return rows
    out = []
    for r in rows:
        f = 1.0
        for d, k in events:
            if r.get("filed", "") <= d:
                f *= k
        out.append({**r, "val": r["val"] / f} if f != 1.0 else r)
    return out


# ---------------------------------------------------------------------------
# Foreign filers (20-F / 40-F): ifrs-full taxonomy
# ---------------------------------------------------------------------------
# UNVERIFIED: tag names below come from the ifrs-full taxonomy documentation, not from a live
# companyfacts payload (the build sandbox had no SEC contact). Verify against TSM, SHEL, NVO
# (see scripts/bootstrap_new_shards.sh) and fix any tag that yields an empty line.
# Units are reported in the filer's presentation currency, so "USD" below is a placeholder that
# `_ifrs_unit` swaps for the filer's own currency ("TWD", "DKK", ...).
IFRS_FORMS = ANNUAL_FORMS
IFRS_FLOW_LINES: dict[str, tuple[list[str], str]] = {
    "revenue": (["Revenue", "RevenueFromContractsWithCustomers"], "USD"),
    "grossProfit": (["GrossProfit"], "USD"),
    "operatingIncome": (["ProfitLossFromOperatingActivities"], "USD"),
    "netIncome": (["ProfitLossAttributableToOwnersOfParent", "ProfitLoss"], "USD"),
    "epsDiluted": (["DilutedEarningsLossPerShare"], "USD/shares"),
    "ocf": (["CashFlowsFromUsedInOperatingActivities"], "USD"),
    "capex": (
        [
            "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
            "PurchaseOfPropertyPlantAndEquipment",
        ],
        "USD",
    ),
    "sbc": (["AdjustmentsForSharebasedPayments"], "USD"),
}
IFRS_INSTANT_LINES: dict[str, list[str]] = {
    "cash": ["CashAndCashEquivalents"],
    "totalAssets": ["Assets"],
    "totalLiabilities": ["Liabilities"],
    "equity": ["EquityAttributableToOwnersOfParent", "Equity"],
    "debt": ["LongtermBorrowings", "Borrowings"],
}


def ifrs_currency(ifrs: dict) -> str | None:
    """Presentation currency: the currency unit (not shares, not per-share) on the newest
    revenue/profit fact. None when no currency unit is found."""
    best: tuple[str, str] | None = None
    for tag in ("Revenue", "RevenueFromContractsWithCustomers", "ProfitLoss", "Assets", "Equity"):
        for unit, rows in ifrs.get(tag, {}).get("units", {}).items():
            if "/" in unit or unit.lower() in ("shares", "pure"):
                continue
            for r in rows:
                if best is None or r.get("end", "") > best[0]:
                    best = (r.get("end", ""), unit)
    return best[1] if best else None


def _ifrs_unit(unit: str, ccy: str) -> str:
    return unit.replace("USD", ccy)


def _statements_from(
    gaap: dict,
    flow_lines: dict[str, tuple[list[str], str]],
    instant_lines: dict[str, list[str]],
    forms: tuple[str, ...],
    ccy: str = "USD",
) -> dict:
    a_lines: dict[str, dict] = {}
    q_lines: dict[str, dict] = {}
    a_tags: dict[str, str | None] = {}
    q_tags: dict[str, str | None] = {}
    units: dict[str, str] = {}
    for name, (tags, unit) in flow_lines.items():
        unit = _ifrs_unit(unit, ccy)
        units[name] = unit
        if unit.endswith("/shares"):  # "USD/shares", or e.g. "TWD/shares" for ifrs-full filers
            gaap = {**gaap, **{
                t: {**gaap[t], "units": {**gaap[t]["units"], unit: split_adjust_rows(gaap[t]["units"][unit])}}
                for t in tags if unit in gaap.get(t, {}).get("units", {})
            }}
        series, a_tags[name] = _pick(
            [(t, {k: v for k, (v, _) in _annual(gaap, [t], unit=unit, forms=forms).items()}) for t in tags]
        )
        a_lines[name] = series
        q_lines[name], q_tags[name] = first_quarterly(gaap, tags, unit)
    quarter_ends = set(q_lines["revenue"]) | set(q_lines["netIncome"])
    for name, tags in instant_lines.items():
        series, a_tags[name] = _pick(
            [
                (t, {k: v for k, (v, _) in _annual(gaap, [t], instant=True, unit=ccy, forms=forms).items()})
                for t in tags
            ]
        )
        a_lines[name] = series
        inst, q_tags[name] = _pick(
            [(t, {k: v for k, (v, _, _) in instants(gaap, [t], ccy).items()}) for t in tags]
        )
        q_lines[name] = {k: v for k, v in inst.items() if k in quarter_ends}
    out = {
        "annual": _assemble(a_lines, a_tags, units, ANNUAL_PERIODS),
        "quarterly": _assemble(q_lines, q_tags, units, QUARTERLY_PERIODS),
    }
    if ccy != "USD":
        out["annual"]["currency"] = out["quarterly"]["currency"] = ccy
    return out


def _has_data(st: dict) -> bool:
    return bool(st["annual"]["periods"] or st["quarterly"]["periods"])


def statements(facts: dict) -> dict:
    """{annual, quarterly} income statement, balance sheet and cash flow lines from companyfacts.

    Annual uses annual-report facts (10-K, 20-F, 40-F, amendments only as a last resort).
    Quarterly uses direct quarter facts, else YTD differencing, else Q4 = FY - (Q1+Q2+Q3) (see
    `quarterly`). Each line uses ONE tag, recorded under `tags`; periods are the union of the
    lines that exist, so a missing revenue tag never blanks the other lines. EPS Q4 is derived the
    same way and is approximate. Tries us-gaap first, then ifrs-full (a 20-F filer can carry only
    dei/us-gaap stubs); a company with neither gets empty periods. ifrs-full filers report in
    their own currency, recorded as `currency` (UNVERIFIED mapping, see IFRS_FLOW_LINES).
    """
    all_facts = facts.get("facts", {})
    gaap = all_facts.get("us-gaap") or {}
    result = None
    if gaap:
        result = _statements_from(gaap, STATEMENT_FLOW_LINES, STATEMENT_INSTANT_LINES, ANNUAL_FORMS)
        if _has_data(result):
            return result
    ifrs = all_facts.get("ifrs-full") or {}
    ccy = ifrs_currency(ifrs) if ifrs else None
    if ccy:
        alt = _statements_from(ifrs, IFRS_FLOW_LINES, IFRS_INSTANT_LINES, IFRS_FORMS, ccy)
        if _has_data(alt) or result is None:
            return alt
    if result is not None:
        return result
    empty = {"periods": [], "lines": {}, "tags": {}}
    return {"annual": empty, "quarterly": dict(empty)}
