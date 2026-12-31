"""CIK -> ticker bridge, checked against the date ranges in Tiingo's ticker list.

Sources in order: owner override, SEC company_tickers.json (current), dei:TradingSymbol
on the last cover page, the ticker prefix of the last filing's XBRL file names, and a
name-resembles-symbol guess that is never accepted without the owner.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from . import config
from .frames import Filer

TIINGO_LIST_URL = "https://apimedia.tiingo.com/docs/tiingo/daily/supported_tickers.zip"
_NAME_NOISE = {
    "INC",
    "CORP",
    "CORPORATION",
    "CO",
    "COMPANY",
    "LTD",
    "PLC",
    "LLC",
    "LP",
    "HOLDINGS",
    "HOLDING",
    "GROUP",
    "THE",
    "DE",
    "NEW",
    "TRUST",
}
# A file-name prefix alone is weak evidence, so filing_name stays below the accept line.
SCORES = {"sec_current": 0.95, "cover_symbol": 0.9, "filing_name": 0.6}
REVIEW = 0.5
# Preferred, warrant, unit and right symbols: BAC-PK, XYZ-WS, or a Nasdaq fifth letter.
_NOT_COMMON = re.compile(r".+-(P.*|W|WS|WT|U|UN|R|RT)|[A-Z]{4}[MNOPRUW]")


@dataclass(frozen=True)
class Listing:
    symbol: str
    exchange: str
    start: dt.date
    end: dt.date


@dataclass(frozen=True)
class Match:
    listing: Listing
    source: str
    confidence: float
    note: str = ""

    @property
    def accepted(self) -> bool:
        return self.confidence >= config.ACCEPT_CONFIDENCE


def normalize_symbol(symbol: str) -> str:
    return symbol.strip().upper().replace(".", "-")


def load_listings(path: Path) -> dict[str, list[Listing]]:
    """USD stocks with a date range, by symbol. Accepts the .zip or a plain .csv."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            text = z.read(z.namelist()[0]).decode("utf-8")
    else:
        text = path.read_text()
    out: dict[str, list[Listing]] = {}
    for r in csv.DictReader(io.StringIO(text)):
        if r["assetType"] != "Stock" or r["priceCurrency"] != "USD":
            continue
        if not r["startDate"] or not r["endDate"]:
            continue
        sym = normalize_symbol(r["ticker"])
        out.setdefault(sym, []).append(
            Listing(
                sym,
                r["exchange"],
                dt.date.fromisoformat(r["startDate"]),
                dt.date.fromisoformat(r["endDate"]),
            )
        )
    return out


def is_common(symbol: str) -> bool:
    return not _NOT_COMMON.fullmatch(normalize_symbol(symbol))


def dates_fit(listing: Listing, filer: Filer) -> bool:
    """The listing covers the company's filing span; a reused ticker usually does not."""
    return (
        listing.start.year <= filer.first_year and listing.end.year >= filer.last_year
    )


def _lookup(symbol: str, filer: Filer, listings: dict[str, list[Listing]]):
    """(fitting listings, used bankruptcy 'Q' suffix) for a hinted symbol."""
    sym = normalize_symbol(symbol)
    for candidate, q in ((sym, False), (sym + "Q", True)):
        fits = [x for x in listings.get(candidate, []) if dates_fit(x, filer)]
        if fits:
            return fits, q
    return [], False


def _primary(symbols: list[str]) -> list[str]:
    """The first common-stock symbol named; later ones are other securities."""
    return [s for s in symbols if is_common(s)][:1]


def _from_source(
    symbols: list[str], source: str, filer: Filer, listings, is_current: bool
) -> Match | None:
    for symbol in _primary(symbols):
        fits, q = _lookup(symbol, filer, listings)
        if not fits:
            continue
        best = max(fits, key=lambda x: x.end)
        past = best.end.year - filer.last_year > config.RUNS_PAST_YEARS
        doubts = []
        if len(fits) > 1:
            doubts.append(f"{len(fits)} listings of {best.symbol} fit the dates")
        if q and not (("OTC" in best.exchange or "PINK" in best.exchange) and not past):
            doubts.append("Q symbol is not a plausible bankruptcy listing")
        if not is_current and past:
            doubts.append("listing runs well past the last SEC year")
        if source == "filing_name":
            doubts.append("file-name prefix only")
        if doubts:
            return Match(best, source, REVIEW, "; ".join(doubts))
        score = SCORES[source] - (0.05 if q else 0.0)
        return Match(best, source, score, "bankruptcy Q symbol" if q else "")
    return None


def name_guesses(filer: Filer, listings, limit: int = 3) -> list[Match]:
    """Symbols that look like an abbreviation of the name. Capped at 0.5: review only."""
    words = [
        w
        for w in re.sub(r"[^A-Z0-9 ]", " ", filer.name.upper().replace("'", "")).split()
        if w not in _NAME_NOISE
    ]
    joined = "".join(words)
    scored = []
    for sym, rows in listings.items():
        core = sym[:-1] if len(sym) == 5 and sym.endswith("Q") else sym
        if len(core) < 2 or not joined or core[0] != joined[0] or not is_common(sym):
            continue
        chars = iter(joined)
        if not all(c in chars for c in core):  # subsequence test
            continue
        fits = [x for x in rows if dates_fit(x, filer)]
        if fits:
            ratio = SequenceMatcher(None, core, joined[: len(core) + 2]).ratio()
            scored.append(
                Match(
                    max(fits, key=lambda x: x.end),
                    "name_guess",
                    round(0.5 * ratio, 3),
                    "name resembles symbol",
                )
            )
    return sorted(scored, key=lambda m: (-m.confidence, m.listing.symbol))[:limit]


def match(
    filer: Filer,
    listings,
    current: dict[int, list[str]],
    hints: dict[int, dict],
    overrides: dict[int, str] | None = None,
) -> list[Match]:
    """Candidate matches, best first; empty if nothing fits."""
    if overrides and filer.cik in overrides:
        rows = listings.get(normalize_symbol(overrides[filer.cik]), [])
        if not overrides[filer.cik]:  # blank: the owner rejects every match
            return []
        if not rows:
            raise ValueError(
                f"overrides.csv: CIK {filer.cik}: {overrides[filer.cik]!r} is not a Tiingo symbol"
            )
        best = max(rows, key=lambda x: (dates_fit(x, filer), x.end))
        return [Match(best, "override", 1.0, "owner override")]
    hint = hints.get(filer.cik, {})
    weak = None
    for source, symbols in (
        ("sec_current", current.get(filer.cik, [])),
        ("cover_symbol", hint.get("cover_symbols", [])),
        ("filing_name", hint.get("filing_symbols", [])),
    ):
        found = _from_source(symbols, source, filer, listings, filer.cik in current)
        if found and found.accepted:
            return [found]
        weak = weak or found
    return [weak] if weak else name_guesses(filer, listings)


def rejected_symbols(filer: Filer, listings, current, hints) -> list[str]:
    """Hinted symbols that Tiingo lists only with dates that do not fit (ticker reuse)."""
    hint = hints.get(filer.cik, {})
    symbols = [
        *current.get(filer.cik, []),
        *hint.get("cover_symbols", []),
        *hint.get("filing_symbols", []),
    ]
    return list(
        dict.fromkeys(
            normalize_symbol(s)
            for s in symbols
            if normalize_symbol(s) in listings and not _lookup(s, filer, listings)[0]
        )
    )
