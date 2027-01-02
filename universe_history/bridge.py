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
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path

from . import alphavantage, config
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
_LEGAL_FORMS = {
    "INC",
    "CORP",
    "CORPORATION",
    "CO",
    "COMPANY",
    "LTD",
    "PLC",
    "LLC",
    "LP",
    "THE",
    "DE",
    "NEW",
}
# A file-name prefix alone is weak evidence, so filing_name stays below the accept line.
SCORES = {"sec_current": 0.95, "cover_symbol": 0.9, "filing_name": 0.6}
REVIEW = 0.5
DATED = 0.85  # confirmed by a dated SEC event
NAME_DATED = 0.8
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
    partial: bool = False  # prices start after the first SEC year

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


def _abbreviates(symbol: str, name: str) -> bool:
    """The symbol is the name's initials, its first word, or 4+ letters starting it."""
    words = [
        w
        for w in re.sub(r"[^A-Z0-9 ]", " ", name.upper().replace("'", "")).split()
        if w not in _LEGAL_FORMS
    ]
    if not words:
        return False
    initials = "".join(w[0] for w in words)
    return symbol in (initials, words[0]) or (
        len(symbol) >= 4 and words[0].startswith(symbol)
    )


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


def _near(day: dt.date, events: list[str], days: int) -> bool:
    return any(abs((day - dt.date.fromisoformat(e)).days) <= days for e in events)


def _delisted_on_end(listing: Listing, events: dict) -> bool:
    """A Form 25 filed by this company dates the listing's last price."""
    return _near(listing.end, events.get("delistings", []), config.DELISTING_DAYS)


def _live(listing: Listing, as_of: dt.date) -> bool:
    return (as_of - listing.end).days <= config.DELISTED_AFTER_DAYS


def _served_by_another(listing: Listing, listings) -> bool:
    """Tiingo serves a symbol's newest listing; one overlapping this window replaces it."""
    margin = dt.timedelta(days=config.DELISTED_AFTER_DAYS)
    return any(
        x.start <= listing.end and x.end > listing.end + margin
        for x in listings.get(listing.symbol, [])
    )


def _from_source(
    symbols: list[str],
    source: str,
    filer: Filer,
    listings,
    is_current: bool,
    events: dict,
    as_of: dt.date,
) -> Match | None:
    for symbol in _primary(symbols):
        fits, q = _lookup(symbol, filer, listings)
        if not fits:
            continue
        if (
            source == "sec_current"
        ):  # SEC says it trades today: an ended row is another's
            fits = [x for x in fits if _live(x, as_of)] or fits
        dated = [x for x in fits if _delisted_on_end(x, events)]
        fits = dated or fits
        best = max(fits, key=lambda x: x.end)
        past = best.end.year - filer.last_year > config.RUNS_PAST_YEARS
        doubts = []
        if len(fits) > 1:
            doubts.append(f"{len(fits)} listings of {best.symbol} fit the dates")
        if q and not (("OTC" in best.exchange or "PINK" in best.exchange) and not past):
            doubts.append("Q symbol is not a plausible bankruptcy listing")
        if not dated and not is_current and past:
            doubts.append("listing runs well past the last SEC year")
        if not dated and source == "filing_name":
            doubts.append("file-name prefix only")
        if doubts:
            return Match(best, source, REVIEW, "; ".join(doubts))
        score = max(SCORES[source], DATED) if dated else SCORES[source]
        notes = [
            "Form 25 date matches the last price" if dated else "",
            "bankruptcy Q symbol" if q else "",
        ]
        return Match(
            best, source, score - (0.05 if q else 0.0), "; ".join(filter(None, notes))
        )
    return None


def _renamed(
    filer: Filer, listings, current: dict, events: dict, as_of: dt.date
) -> Match | None:
    """SEC's current ticker whose history starts at a documented rename or re-listing."""
    for symbol in _primary(current.get(filer.cik, [])[:1]):
        live = [
            x for x in listings.get(normalize_symbol(symbol), []) if _live(x, as_of)
        ]
        if len(live) != 1:
            return None
        listing = live[0]
        dates = events.get("renames", []) + events.get("registrations", [])
        if (
            listing.start.year > filer.first_year
            and listing.end.year >= filer.last_year
            and _near(listing.start, dates, config.RENAME_DAYS)
        ):
            note = f"partial coverage: prices start {listing.start} (documented rename or listing)"
            return Match(listing, "sec_current", DATED, note, partial=True)
    return None


def name_guesses(filer: Filer, listings, limit: int | None = 3) -> list[Match]:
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
    current,
    hints,
    overrides=None,
    evidence=None,
    as_of: dt.date | None = None,
    av: alphavantage.Index | None = None,
) -> list[Match]:
    """Candidate matches, best first; empty if nothing fits."""
    as_of = as_of or max(x.end for rows in listings.values() for x in rows)
    found = _candidates(filer, listings, current, hints, overrides, evidence, as_of, av)
    if not found or not found[0].accepted or found[0].source == "override":
        return found
    if filer.cik in config.TRACKING_STOCK_CIKS:
        note = "tracking stock: questionable, the float covers several share groups"
    elif _served_by_another(found[0].listing, listings):
        note = "Tiingo serves a later listing of this symbol"
    else:
        return found
    return [replace(found[0], confidence=REVIEW, note=note)]


def _alpha_vantage(
    filer: Filer, listings, current: dict, events: dict, hint: dict, index
) -> Match | None:
    """A delisted symbol that Alpha Vantage files under the same company name."""
    if filer.cik in current or not index:
        return None
    # this filer's final Form 25 and last filing only: an earlier Form 25 delisted something else
    anchors = sorted(events.get("delistings", []))[-1:]
    anchors += [f for f in filer.filed_dates if f][-1:]
    found, name_doubt = alphavantage.candidates(
        filer.name, filer.first_year, anchors, index, events.get("former_names", [])
    )
    rows = [r for r in found if is_common(r.symbol)]
    if not rows:
        return None
    row = rows[0]
    tiingo = listings.get(row.symbol, [])
    fits = [
        x
        for x in tiingo
        if dates_fit(x, filer)
        and _near(x.end, [row.delisted.isoformat()], config.AV_DELIST_DAYS)
    ]
    listing = (
        fits[0]
        if len(fits) == 1
        else Listing(row.symbol, row.exchange, row.ipo, row.delisted)
    )
    doubts = [name_doubt] if name_doubt else []
    if len(rows) > 1:
        doubts.append(f"{len(rows)} Alpha Vantage rows fit the name and dates")
    reused_today = any(
        row.symbol == normalize_symbol(t) for ts in current.values() for t in ts
    )
    if len(index.symbols[row.symbol]) > 1 or len(tiingo) > 1 or reused_today:
        doubts.append("reused symbol")
    if tiingo and len(fits) != 1:
        doubts.append("Tiingo's dates for the symbol do not fit")
    if row.delisted.year < filer.last_year:
        doubts.append("delisted before the last float")
    cover = _primary(hint.get("cover_symbols", []))
    if cover and row.symbol not in (
        normalize_symbol(cover[0]),
        normalize_symbol(cover[0]) + "Q",
    ):
        doubts.append(f"cover page names {normalize_symbol(cover[0])}")
    if doubts:
        return Match(listing, "av_delisted", REVIEW, "; ".join(doubts))
    return Match(
        listing, "av_delisted", DATED, f"Alpha Vantage name, delisted {row.delisted}"
    )


def _candidates(
    filer: Filer,
    listings,
    current: dict[int, list[str]],
    hints: dict[int, dict],
    overrides: dict[int, str] | None = None,
    evidence: dict[int, dict] | None = None,
    as_of: dt.date | None = None,
    av: alphavantage.Index | None = None,
) -> list[Match]:
    """Matches from each source in order, before the guards in match()."""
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
    events = (evidence or {}).get(filer.cik, {})
    weak = None
    for source, symbols in (
        # If SEC lists a preferred or note first, later symbols are not trusted as the stock.
        ("sec_current", current.get(filer.cik, [])[:1]),
        ("cover_symbol", hint.get("cover_symbols", [])),
        ("filing_name", hint.get("filing_symbols", [])),
    ):
        found = _from_source(
            symbols, source, filer, listings, filer.cik in current, events, as_of
        )
        if found and found.accepted:
            return [found]
        weak = weak or found
    renamed = _renamed(filer, listings, current, events, as_of)
    if renamed:
        return [renamed]
    named = _alpha_vantage(filer, listings, current, events, hint, av)
    if named and (named.accepted or not weak):
        return [named]
    if weak:
        return [weak]
    guesses = name_guesses(filer, listings, limit=None)
    # A merger date alone also fits unrelated symbols, so the name must clearly abbreviate.
    dated = [
        g
        for g in guesses
        if _delisted_on_end(g.listing, events)
        and _abbreviates(g.listing.symbol, filer.name)
    ]
    if len(dated) == 1 and filer.cik not in current:
        note = "name resembles symbol and Form 25 date matches the last price"
        return [
            replace(dated[0], source="name_delisting", confidence=NAME_DATED, note=note)
        ]
    return guesses[:3]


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
