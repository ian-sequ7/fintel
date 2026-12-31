"""Readers for the cached downloads, and parsers for SEC filing pages (no network)."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from .bridge import normalize_symbol

_SCHEMA = re.compile(r"([a-z]{1,6})-\d{8}\.xsd")
_COVER = re.compile(
    r"defref_dei_TradingSymbol\b.*?<td class=\"text\">\s*([A-Za-z0-9.\-]{1,8})\s*<", re.S)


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
    return {int(k): v for k, v in json.loads(path.read_text()).items()} if path.exists() else {}


def load_overrides(data_dir: Path) -> dict[int, str]:
    """Owner decisions: overrides.csv with columns cik,ticker (blank ticker = reject)."""
    path = data_dir / "overrides.csv"
    if not path.exists():
        return {}
    with path.open(newline="") as f:
        return {int(r["cik"]): (r["ticker"] or "").strip() for r in csv.DictReader(f)}
