"""
13F-HR holdings and quarter-over-quarter changes straight from SEC EDGAR (free).

Pure functions (parse, aggregate, amend, diff, stale) are unit-tested with fixture XML.
Fetching reuses the sec_facts contact, pacing and retries.

Rules (docs/SPEC-smartmoney.md):
- Options (putCall set) and non-SH rows (PRN) are excluded.
- Same CUSIP across several manager lines is summed.
- Values are dollars for reports dated 2023-01-01 or later, else thousands (x1000).
- 13F-HR/A: RESTATEMENT replaces the report; NEW HOLDINGS adds to it.
"""

from __future__ import annotations

import datetime as dt
import statistics
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from adapters import sec_facts

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"
DOLLAR_RULE_START = "2023-01-01"
BAND = 0.05  # shares must move more than 5% to count as ADDED / TRIMMED
SPLIT_VALUE_BAND = 0.02
PRICE_SANITY_RANGE = (2.0, 3000.0)  # median implied $/share outside this means wrong units


@dataclass(frozen=True)
class InfoRow:
    cusip: str
    name: str
    shares: int
    value: float  # as reported (dollars or thousands, see value_multiplier)
    put_call: str | None
    unit: str  # SH or PRN


@dataclass
class Holding:
    name: str
    shares: int
    value: float  # dollars


@dataclass(frozen=True)
class FilingRef:
    accession: str
    form: str
    filed: str
    period: str


@dataclass
class Snapshot:
    period: str
    filed: str
    holdings: dict[str, Holding]  # keyed by CUSIP
    warnings: list[str] = field(default_factory=list)


@dataclass
class Change:
    key: str
    name: str
    shares: int
    value: float
    change: str
    shares_prev: int | None
    change_pct: float | None
    note: str | None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(el: ET.Element, name: str) -> str | None:
    for node in el.iter():
        if _local(node.tag) == name and node.text and node.text.strip():
            return node.text.strip()
    return None


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_infotable(xml_text: str) -> list[InfoRow]:
    rows: list[InfoRow] = []
    for el in ET.fromstring(xml_text).iter():
        if _local(el.tag) != "infoTable":
            continue
        cusip = (_child_text(el, "cusip") or "").upper()
        shares = _child_text(el, "sshPrnamt")
        value = _child_text(el, "value")
        if not cusip or shares is None or value is None:
            continue
        rows.append(
            InfoRow(
                cusip=cusip,
                name=_child_text(el, "nameOfIssuer") or "",
                shares=int(float(shares.replace(",", ""))),
                value=float(value.replace(",", "")),
                put_call=(_child_text(el, "putCall") or "").upper() or None,
                unit=(_child_text(el, "sshPrnamtType") or "").upper(),
            )
        )
    return rows


def parse_amendment_type(primary_xml: str) -> str | None:
    value = _child_text(ET.fromstring(primary_xml), "amendmentType")
    return value.upper() if value else None


def parse_submissions(sub: dict) -> list[FilingRef]:
    r = sub["filings"]["recent"]
    refs = [
        FilingRef(acc, form, filed, period)
        for acc, form, filed, period in zip(
            r["accessionNumber"], r["form"], r["filingDate"], r["reportDate"], strict=True
        )
        if form in ("13F-HR", "13F-HR/A") and period
    ]
    return sorted(refs, key=lambda x: (x.filed, x.accession))


def select_periods(refs: list[FilingRef], n: int = 2) -> list[tuple[str, list[FilingRef]]]:
    """Latest n report periods (newest first), each with its filings in filing order."""
    by_period: dict[str, list[FilingRef]] = {}
    for ref in refs:
        by_period.setdefault(ref.period, []).append(ref)
    return [(p, by_period[p]) for p in sorted(by_period, reverse=True)[:n]]


def find_infotable_name(index: dict) -> str:
    items = index.get("directory", {}).get("item", [])
    xmls = [
        i for i in items if i["name"].lower().endswith(".xml") and i["name"] != "primary_doc.xml"
    ]
    if not xmls:
        raise sec_facts.SecError("no information table XML in filing index")
    return max(xmls, key=lambda i: int(i.get("size") or 0))["name"]


# ---------------------------------------------------------------------------
# Amendments, aggregation, units
# ---------------------------------------------------------------------------


def apply_amendments(
    filings: list[tuple[FilingRef, str | None, list[InfoRow]]],
) -> tuple[list[InfoRow], list[str]]:
    """Combine one period's filings (original first, then amendments by filing date)."""
    rows: list[InfoRow] = []
    warnings: list[str] = []
    for ref, amend_type, parsed in sorted(filings, key=lambda f: (f[0].filed, f[0].accession)):
        if ref.form == "13F-HR":
            rows = parsed
        elif amend_type == "RESTATEMENT":
            rows = parsed
        elif amend_type == "NEW HOLDINGS":
            rows = rows + parsed
        else:
            warnings.append(f"{ref.accession}: amendment type {amend_type!r} ignored")
    return rows, warnings


def value_multiplier(period: str) -> int:
    return 1 if period >= DOLLAR_RULE_START else 1000


def aggregate(rows: list[InfoRow], period: str) -> dict[str, Holding]:
    """Drop options and PRN rows, sum by CUSIP, normalize value to dollars."""
    mult = value_multiplier(period)
    out: dict[str, Holding] = {}
    for r in rows:
        if r.put_call or r.unit != "SH" or r.shares <= 0:
            continue
        h = out.get(r.cusip)
        if h is None:
            out[r.cusip] = Holding(r.name, r.shares, r.value * mult)
        else:
            h.shares += r.shares
            h.value += r.value * mult
    return out


def _median_price(holdings: dict[str, Holding]) -> float | None:
    prices = [h.value / h.shares for h in holdings.values() if h.shares > 0]
    return statistics.median(prices) if prices else None


def fix_units(holdings: dict[str, Holding]) -> tuple[dict[str, Holding], str | None]:
    """Sanity-check value units against shares x price (median implied $/share).

    The date rule is only a default: some filers still report thousands after 2023.
    If the median is implausible and x1000 (or /1000) lands in range, correct and say so;
    if nothing fixes it, warn and leave values as reported.
    """
    med = _median_price(holdings)
    lo, hi = PRICE_SANITY_RANGE
    if med is None or lo <= med <= hi:
        return holdings, None
    for factor, label in ((1000, "x1000"), (0.001, "/1000")):
        if lo <= med * factor <= hi:
            fixed = {k: Holding(h.name, h.shares, h.value * factor) for k, h in holdings.items()}
            return fixed, (
                f"median implied price ${med:,.2f}/share is implausible; "
                f"values scaled {label} (filer's unit differs from the date rule)"
            )
    return holdings, f"median implied price ${med:,.2f}/share is outside ${lo:g}-${hi:g}; value units unverified"


# ---------------------------------------------------------------------------
# Diff and staleness
# ---------------------------------------------------------------------------


def _classify(cur: Holding, prev: Holding) -> tuple[str, float, str | None]:
    pct = cur.shares / prev.shares - 1
    if abs(pct) <= BAND:
        return "UNCHANGED", pct, None
    direction = "ADDED" if pct > 0 else "TRIMMED"
    if prev.value > 0 and prev.shares > 0 and cur.shares > 0:
        value_pct = cur.value / prev.value - 1
        price_pct = (cur.value / cur.shares) / (prev.value / prev.shares) - 1
        if abs(value_pct) < SPLIT_VALUE_BAND and price_pct * pct < 0:
            note = (
                f"possible split: shares {pct:+.0%}, price {price_pct:+.0%}, "
                f"value {value_pct:+.1%}; treated as unchanged"
            )
            return "UNCHANGED", pct, note
    return direction, pct, None


def diff_holdings(cur: dict[str, Holding], prev: dict[str, Holding] | None) -> list[Change]:
    """Diff two snapshots keyed identically (CUSIP or ticker). SOLD_OUT rows have shares 0."""
    changes: list[Change] = []
    if prev is None:
        note = "no prior quarter to compare"
        return [
            Change(k, h.name, h.shares, h.value, "UNCHANGED", None, None, note)
            for k, h in cur.items()
        ]
    for k, h in cur.items():
        p = prev.get(k)
        if p is None:
            changes.append(Change(k, h.name, h.shares, h.value, "NEW", None, None, None))
            continue
        kind, pct, note = _classify(h, p)
        changes.append(
            Change(k, h.name, h.shares, h.value, kind, p.shares, round(pct * 100, 2), note)
        )
    for k, p in prev.items():
        if k not in cur:
            changes.append(Change(k, p.name, 0, 0.0, "SOLD_OUT", p.shares, -100.0, None))
    return changes


def _quarter_index(period: str) -> int:
    d = dt.date.fromisoformat(period)
    return d.year * 4 + (d.month - 1) // 3


def is_stale(period: str, newest_period: str) -> bool:
    """Stale when more than one quarter behind the newest period across funds."""
    return _quarter_index(newest_period) - _quarter_index(period) > 1


# ---------------------------------------------------------------------------
# SEC fetch
# ---------------------------------------------------------------------------


def _archive(cik: int, accession: str, name: str) -> str:
    return ARCHIVE_URL.format(cik=cik, acc=accession.replace("-", ""), name=name)


def fetch_period(cik: int, period: str, refs: list[FilingRef]) -> Snapshot:
    filings: list[tuple[FilingRef, str | None, list[InfoRow]]] = []
    for ref in refs:
        amend_type = None
        if ref.form == "13F-HR/A":
            amend_type = parse_amendment_type(
                sec_facts.get_text(_archive(cik, ref.accession, "primary_doc.xml"))
            )
        index = sec_facts._get_json(_archive(cik, ref.accession, "index.json"))
        xml = sec_facts.get_text(_archive(cik, ref.accession, find_infotable_name(index)))
        filings.append((ref, amend_type, parse_infotable(xml)))
    rows, warnings = apply_amendments(filings)
    holdings, warn = fix_units(aggregate(rows, period))
    if warn:
        warnings.append(warn)
    return Snapshot(period, max(r.filed for r in refs), holdings, warnings)


def fetch_snapshots(cik: int, n: int = 2) -> list[Snapshot]:
    """Latest n 13F snapshots for a filer, newest first."""
    sub = sec_facts._get_json(SUBMISSIONS_URL.format(cik=cik))
    periods = select_periods(parse_submissions(sub), n)
    if not periods:
        raise sec_facts.SecError(f"no 13F-HR filings found for CIK {cik}")
    return [fetch_period(cik, period, refs) for period, refs in periods]

