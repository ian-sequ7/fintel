"""
Fund holdings from the latest SEC N-PORT-P for one series (free proxy for Congress ETFs).

A trust files one NPORT-P per series, so the seriesId inside the XML is the filter.
Filings are scanned newest first, reading only the header to match the series.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from adapters import sec_facts

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/primary_doc.xml"
MF_TICKERS_URL = "https://www.sec.gov/files/company_tickers_mf.json"
HEADER_BYTES = 4000
MAX_SCAN = 150
_SERIES_RE = re.compile(r"<seriesId>\s*(S\d+)\s*</seriesId>")


@dataclass
class NportHolding:
    name: str
    cusip: str | None
    ticker: str | None
    pct: float


@dataclass
class NportReport:
    series_id: str
    series_name: str
    as_of: str
    filed: str
    holdings: list[NportHolding]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el: ET.Element, name: str) -> ET.Element | None:
    return next((n for n in el.iter() if _local(n.tag) == name), None)


def _text(el: ET.Element, name: str) -> str | None:
    n = _find(el, name)
    return n.text.strip() if n is not None and n.text and n.text.strip() else None


def header_series_id(xml_head: str) -> str | None:
    m = _SERIES_RE.search(xml_head)
    return m.group(1) if m else None


def parse_nport(xml_text: str, filed: str) -> NportReport:
    root = ET.fromstring(xml_text)
    gen = _find(root, "genInfo")
    if gen is None:
        raise sec_facts.SecError("N-PORT XML has no genInfo")
    holdings: list[NportHolding] = []
    for el in root.iter():
        if _local(el.tag) != "invstOrSec":
            continue
        pct = _text(el, "pctVal")
        name = _text(el, "name")
        if pct is None or name is None:
            continue
        ticker_el = _find(el, "ticker")
        ticker = (ticker_el.get("value") or "").strip().upper() if ticker_el is not None else ""
        cusip = (_text(el, "cusip") or "").upper()
        holdings.append(
            NportHolding(
                name=name,
                cusip=cusip if cusip and cusip != "N/A" and cusip != "000000000" else None,
                ticker=ticker or None,
                pct=float(pct),
            )
        )
    return NportReport(
        series_id=_text(gen, "seriesId") or "",
        series_name=_text(gen, "seriesName") or "",
        as_of=_text(gen, "repPdDate") or _text(gen, "repPdEnd") or "",
        filed=filed,
        holdings=holdings,
    )


def find_series_accession(cik: int, series_id: str) -> tuple[str, str] | None:
    """(accession, filed) of the newest NPORT-P for the series, or None."""
    sub = sec_facts._get_json(SUBMISSIONS_URL.format(cik=cik))
    r = sub["filings"]["recent"]
    cands = sorted(
        (
            (filed, acc)
            for form, filed, acc in zip(r["form"], r["filingDate"], r["accessionNumber"], strict=True)
            if form == "NPORT-P"
        ),
        reverse=True,
    )
    for filed, acc in cands[:MAX_SCAN]:
        head = sec_facts.get_text(
            ARCHIVE_URL.format(cik=cik, acc=acc.replace("-", "")), max_bytes=HEADER_BYTES
        )
        if header_series_id(head) == series_id:
            return acc, filed
    return None


def fetch_latest(cik: int, series_id: str) -> NportReport | None:
    found = find_series_accession(cik, series_id)
    if found is None:
        return None
    acc, filed = found
    report = parse_nport(
        sec_facts.get_text(ARCHIVE_URL.format(cik=cik, acc=acc.replace("-", ""))), filed
    )
    if report.series_id != series_id:
        raise sec_facts.SecError(f"series mismatch: wanted {series_id}, got {report.series_id}")
    return report


def find_series_by_symbol(symbol: str) -> tuple[int, str] | None:
    """(trust CIK, seriesId) for a fund ticker from SEC company_tickers_mf.json, else None."""
    data = sec_facts._cached("company_tickers_mf.json", MF_TICKERS_URL, 24 * 7)
    fields = data["fields"]
    for row in data["data"]:
        d = dict(zip(fields, row, strict=True))
        if str(d.get("symbol", "")).upper() == symbol.upper():
            return int(d["cik"]), str(d["seriesId"])
    return None
