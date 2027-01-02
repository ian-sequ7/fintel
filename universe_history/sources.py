"""Readers for the cached downloads, and parsers for SEC filing pages (no network)."""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
from pathlib import Path

from .bridge import normalize_symbol

_SCHEMA = re.compile(r"([a-z]{1,6})-\d{8}\.xsd")
_COVER = re.compile(
    r"defref_dei_TradingSymbol\b(?:(?!</tr>).)*?<td class=\"text\">\s*([A-Za-z0-9.\-]{1,8})\s*<",
    re.S,
)


def filing_symbols(index: dict) -> list[str]:
    """Ticker prefix of the XBRL schema file in a filing's index.json (celg-20181231.xsd)."""
    names = [i["name"] for i in index.get("directory", {}).get("item", [])]
    return [normalize_symbol(m.group(1)) for n in names if (m := _SCHEMA.fullmatch(n))]


def cover_symbols(cover_html: str) -> list[str]:
    """dei:TradingSymbol values on the rendered cover page (R1.htm)."""
    return list(dict.fromkeys(normalize_symbol(s) for s in _COVER.findall(cover_html)))


def current_tickers(company_tickers: dict) -> dict[int, list[str]]:
    """company_tickers.json -> {cik: [tickers]}, keeping SEC's order (primary first)."""
    out: dict[int, list[str]] = {}
    for row in company_tickers.values():
        out.setdefault(int(row["cik_str"]), []).append(row["ticker"])
    return out


def load_current(data_dir: Path) -> dict[int, list[str]]:
    return current_tickers(json.loads((data_dir / "company_tickers.json").read_text()))


def load_hints(data_dir: Path) -> dict[int, dict]:
    path = data_dir / "cover_hints.json"
    return (
        {int(k): v for k, v in json.loads(path.read_text()).items()}
        if path.exists()
        else {}
    )


def load_overrides(data_dir: Path) -> dict[int, str]:
    """Owner decisions: overrides.csv with columns cik,ticker (blank ticker = reject)."""
    path = data_dir / "overrides.csv"
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not {"cik", "ticker"} <= set(reader.fieldnames or []):
            raise ValueError(f"{path}: header must be cik,ticker")
        return {int(r["cik"]): (r["ticker"] or "").strip() for r in reader}


def parse_index(text: str) -> dict[str, str]:
    """EDGAR full-index (CIK|Company|Form|Date Filed|Filename) -> {accession: filed date}."""
    out = {}
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) != 5 or not parts[0].isdigit():
            continue
        dt.date.fromisoformat(parts[3])
        out[parts[4].rsplit("/", 1)[-1].removesuffix(".txt")] = parts[3]
    return out


def load_filed(data_dir: Path) -> dict[str, str]:
    paths = sorted((data_dir / "index").glob("*.idx"))
    if not paths:
        raise FileNotFoundError(
            f"{data_dir / 'index'} empty: run the fetch_frames script"
        )
    out: dict[str, str] = {}
    for path in paths:
        out.update(parse_index(path.read_text(encoding="latin-1")))
    return out


EVIDENCE_FORMS = {"delistings": ("25", "25-NSE"), "registrations": ("8-A12B", "8-A12G")}


def evidence(submissions: dict, older: list[dict] = ()) -> dict:
    """Dated events from a submissions JSON (plus its older filing pages)."""
    out = {
        "sic": submissions.get("sic") or "",
        "renames": [
            n["to"][:10] for n in submissions.get("formerNames", []) if n.get("to")
        ],
        "delistings": [],
        "registrations": [],
    }
    former = [
        {"name": n["name"], "from": n["from"][:10], "to": n["to"][:10]}
        for n in submissions.get("formerNames", [])
        if n.get("from") and n.get("to")
    ]
    if former:  # a name without both dates cannot be matched
        out["former_names"] = former
    for page in [submissions["filings"]["recent"], *older]:
        for form, filed in zip(page["form"], page["filingDate"]):
            for key, forms in EVIDENCE_FORMS.items():
                if form in forms:
                    out[key].append(filed)
    return out


def load_evidence(data_dir: Path) -> dict[int, dict]:
    return {
        int(p.stem): json.loads(p.read_text())
        for p in (data_dir / "submissions").glob("*.json")
    }
