"""Find and fetch 10-Q/10-K documents from EDGAR.

Requests go through adapters.sec_facts, which sends the FINTEL_SEC_CONTACT User-Agent and paces
under SEC's 10 requests/second limit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from adapters import sec_facts

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"
FORMS = ("10-Q", "10-K")
AMENDMENTS = tuple(f"{f}/A" for f in FORMS)
_ACCESSION = re.compile(r"^\d{10}-\d{2}-\d{6}$")


@dataclass(frozen=True)
class Filing:
    cik: int
    accession: str
    form: str
    filed: str
    document: str

    @property
    def url(self) -> str:
        return ARCHIVE_URL.format(cik=self.cik, acc=self.accession.replace("-", ""), name=self.document)


def _list_filings(cik: int, submissions: dict) -> list[Filing]:
    r = submissions.get("filings", {}).get("recent", {})
    rows = zip(
        r.get("accessionNumber", []),
        r.get("form", []),
        r.get("filingDate", []),
        r.get("primaryDocument", []),
    )
    out = [
        Filing(cik, acc, form, filed, doc)
        for acc, form, filed, doc in rows
        if form in FORMS + AMENDMENTS and doc and _ACCESSION.fullmatch(acc)
    ]
    return sorted(out, key=lambda f: f.filed, reverse=True)


def latest_and_prior(ticker: str, form: str | None = None) -> tuple[Filing, Filing | None, list[Filing]]:
    """Latest 10-Q/10-K (or the latest of `form`) and the one to compare risk factors against.

    The prior filing is the previous one of the same form, else the previous 10-Q/10-K.
    Also returns amendments filed since the latest one; they are reported, not read.
    """
    cik = sec_facts.ticker_to_cik(ticker)
    if cik is None:
        raise sec_facts.SecError(f"no SEC CIK for ticker {ticker}")
    listed = _list_filings(cik, sec_facts._get_json(SUBMISSIONS_URL.format(cik=cik)))
    filings = [f for f in listed if f.form in FORMS]
    wanted = [f for f in filings if form in (None, f.form)]
    if not wanted:
        raise sec_facts.SecError(f"no {form or '10-Q/10-K'} in recent filings for {ticker}")
    latest = wanted[0]
    older = filings[filings.index(latest) + 1 :]
    prior = next((f for f in older if f.form == latest.form), older[0] if older else None)
    amended = [
        f for f in listed
        if f.form in AMENDMENTS and f.filed >= latest.filed and form in (None, f.form.removesuffix("/A"))
    ]
    return latest, prior, amended


def fetch_document(filing: Filing, cache_dir: Path) -> str:
    """Primary document HTML. Filings never change, so the disk cache has no expiry."""
    path = cache_dir / f"{filing.accession}.htm"
    if path.exists():
        return path.read_text(encoding="utf-8")
    html = sec_facts.get_text(filing.url)
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(path)
    return html
