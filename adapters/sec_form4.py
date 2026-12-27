"""
SEC Form 4 (insider transactions) straight from EDGAR: no key, SEC pacing from sec_facts.

Flow: issuer submissions JSON -> Form 4 accessions -> raw ownership XML -> non-derivative rows.

Raw XML path: the submissions `primaryDocument` of a Form 4 is the XSL-rendered view
(`xslF345X05/form4.xml`); the raw XML is the same file name at the accession root
(`.../{accession-no-dashes}/form4.xml`). Checked live, see docs/SPEC-stock-terminal.md.

Row keys match domain/insider_context.insider_summary (transaction_date, transaction_code,
shares_change, transaction_price) plus name, title, accession, is10b5_1.
Form 4/A amendments are skipped (they restate a filing already listed; counting both would double).
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from adapters import sec_facts

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"
FORM = "4"


# Opt-in per-run cache (enable_run_cache) so insider_context and sec_shards fetch each submissions
# JSON and Form 4 XML once per process. Off by default: nothing is retained between calls.
_RUN_CACHE: dict[str, object] | None = None
_RECENT_KEYS = ("accessionNumber", "form", "filingDate", "primaryDocument")


def enable_run_cache() -> None:
    global _RUN_CACHE
    _RUN_CACHE = {}


def disable_run_cache() -> None:
    global _RUN_CACHE
    _RUN_CACHE = None


def get_submissions(cik: int) -> dict:
    """Issuer submissions JSON (trimmed to the filings.recent columns when the run cache is on)."""
    url = SUBMISSIONS_URL.format(cik=cik)
    if _RUN_CACHE is not None and url in _RUN_CACHE:
        return _RUN_CACHE[url]  # type: ignore[return-value]
    sub = sec_facts._get_json(url)
    if _RUN_CACHE is not None:
        recent = sub.get("filings", {}).get("recent", {})
        sub = {"filings": {"recent": {k: recent.get(k, []) for k in _RECENT_KEYS}}}
        _RUN_CACHE[url] = sub
    return sub


def _get_xml(url: str) -> str:
    if _RUN_CACHE is not None and url in _RUN_CACHE:
        return _RUN_CACHE[url]  # type: ignore[return-value]
    xml = sec_facts.get_text(url)
    if _RUN_CACHE is not None:
        _RUN_CACHE[url] = xml
    return xml


@dataclass(frozen=True)
class Form4Ref:
    accession: str
    filed: str
    primary_doc: str


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element | None, path: str) -> ET.Element | None:
    """First descendant chain by local names, e.g. 'transactionAmounts/transactionShares'."""
    cur = el
    for part in path.split("/"):
        if cur is None:
            return None
        cur = next((c for c in cur if _local(c.tag) == part), None)
    return cur


def _text(el: ET.Element | None, path: str) -> str | None:
    """Text of `path`, looking through an optional <value> wrapper."""
    node = _child(el, path)
    if node is None:
        return None
    v = _child(node, "value")
    raw = (v if v is not None else node).text
    return raw.strip() if raw and raw.strip() else None


def _num(raw: str | None) -> float | None:
    try:
        return float(raw.replace(",", "")) if raw else None
    except ValueError:
        return None


def list_form4(sub: dict, since: dt.date) -> list[Form4Ref]:
    """Form 4 filings (not 4/A) in an issuer submissions payload filed on/after `since`."""
    r = sub.get("filings", {}).get("recent", {})
    refs = [
        Form4Ref(acc, filed, doc)
        for acc, form, filed, doc in zip(
            r.get("accessionNumber", []),
            r.get("form", []),
            r.get("filingDate", []),
            r.get("primaryDocument", []),
            strict=False,
        )
        if form == FORM and filed >= since.isoformat()
    ]
    return sorted(refs, key=lambda x: (x.filed, x.accession), reverse=True)


def raw_xml_url(cik: int, ref: Form4Ref) -> str:
    name = ref.primary_doc.rsplit("/", 1)[-1]  # drop the xslF345X0N/ rendering prefix
    return ARCHIVE_URL.format(cik=cik, acc=ref.accession.replace("-", ""), name=name)


def _owner(root: ET.Element) -> tuple[str, str]:
    """(name, title) of the first reporting owner. Joint filings list several; the first is used."""
    owner = next((c for c in root if _local(c.tag) == "reportingOwner"), None)
    name = _text(owner, "reportingOwnerId/rptOwnerName") or ""
    rel = _child(owner, "reportingOwnerRelationship")
    title = _text(rel, "officerTitle")
    if not title:
        flags = [
            label
            for tag, label in (
                ("isDirector", "Director"),
                ("isTenPercentOwner", "10% owner"),
                ("isOther", "Other"),
            )
            if (_text(rel, tag) or "").lower() in ("1", "true")
        ]
        title = ", ".join(flags)
    return name, title


def parse_form4(xml_text: str, accession: str) -> list[dict]:
    """Non-derivative transactions of one Form 4 as rows (empty list if there are none)."""
    root = ET.fromstring(xml_text)
    name, title = _owner(root)
    # Document-level flag, added to Form 4 in 2023 (checked live: <aff10b5One>1</aff10b5One>).
    flag = (_text(root, "aff10b5One") or "").lower() in ("1", "true")
    table = next((c for c in root if _local(c.tag) == "nonDerivativeTable"), None)
    rows: list[dict] = []
    for t in table if table is not None else []:
        if _local(t.tag) != "nonDerivativeTransaction":
            continue
        shares = _num(_text(t, "transactionAmounts/transactionShares"))
        rows.append(
            {
                "transaction_date": _text(t, "transactionDate"),
                "transaction_code": _text(t, "transactionCoding/transactionCode") or "",
                "shares_change": abs(shares) if shares is not None else None,
                "transaction_price": _num(
                    _text(t, "transactionAmounts/transactionPricePerShare")
                ),
                "acquired_disposed": _text(
                    t, "transactionAmounts/transactionAcquiredDisposedCode"
                ),
                "shares_after": _num(
                    _text(t, "postTransactionAmounts/sharesOwnedFollowingTransaction")
                ),
                "name": name,
                "title": title,
                "accession": accession,
                "is10b5_1": flag,
            }
        )
    return rows


def fetch_rows(cik: int, refs: list[Form4Ref]) -> list[dict]:
    """Download and parse each filing. A filing that fails to fetch or parse raises SecError."""
    out: list[dict] = []
    for ref in refs:
        try:
            xml = _get_xml(raw_xml_url(cik, ref))
            rows = parse_form4(xml, ref.accession)
        except ET.ParseError as e:
            raise sec_facts.SecError(
                f"Form 4 {ref.accession}: invalid XML ({e})"
            ) from None
        for r in rows:
            r["filed"] = ref.filed
        out.extend(rows)
    return out


def fetch_form4(cik: int, as_of: dt.date, days: int = 90) -> list[dict]:
    """All non-derivative rows for filings in the last `days` days (one submissions call)."""
    sub = get_submissions(cik)
    return fetch_rows(cik, list_form4(sub, as_of - dt.timedelta(days=days)))
