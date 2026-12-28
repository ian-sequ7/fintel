"""
Top institutional holders per ticker from the SEC "Form 13F Data Sets" zip (free, bulk).

Flow: scrape the data-sets page for the newest zip -> download once to data/cache/sec_13f
(gitignored) -> stream SUBMISSION, COVERPAGE, INFOTABLE tab-separated files without
unpacking -> keep rows for universe CUSIPs in the latest PERIODOFREPORT -> per ticker, the
top holders by value and the number of filers.

Rules reused from adapters/sec_13f_v2 (apply_amendments, aggregate): RESTATEMENT replaces the
filer's report, NEW HOLDINGS adds to it, options (PUTCALL) and PRN rows are dropped, VALUE is
whole dollars (reports dated 2023 or later).

Ticker to CUSIP: OpenFIGI cannot return a CUSIP, so the mapping runs the other way. One pass
over INFOTABLE totals value per CUSIP; the CUSIPs with the most value are resolved to tickers
with adapters/openfigi.py (keyless, cached in the committed data/cusip_tickers.json, then
exact-name fallback). Large caps sit at the top of that ranking, so a few hundred lookups
cover the S&P 500 and later runs are served from the cache.

13F caveat: parent filers and sub-advisers can report the same shares. Holders are shown as
filed and never summed into a "% institutional" figure.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import time
import urllib.request
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path

from adapters import openfigi, sec_13f_v2, sec_facts

DATASETS_PAGE = "https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets"
CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache" / "sec_13f"
TOP_N = 25
MAX_RESOLVE = 1500  # most valuable CUSIPs sent to OpenFIGI on a cold cache
_ZIP_HREF = re.compile(r'href="([^"]*_form13f\.zip)"', re.IGNORECASE)
_DATE_FORMATS = ("%d-%b-%Y", "%Y-%m-%d")
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
)}  # fmt: skip


def parse_date(raw: str) -> str:
    """'30-NOV-2026' or '2026-11-30' -> '2026-11-30'; '' if unparseable."""
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(raw.strip().title(), fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _zip_end_date(url: str) -> str:
    """End date of a data-set window from its file name, for picking the newest zip.

    '01sep2026-30nov2026_form13f.zip' -> 2026-11-30; '2023q4_form13f.zip' -> 2023-12-31.
    """
    name = url.rsplit("/", 1)[-1].lower()
    m = re.match(r"\d{2}[a-z]{3}\d{4}-(\d{2})([a-z]{3})(\d{4})_", name)
    if m:
        return f"{m.group(3)}-{_MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}"
    m = re.match(r"(\d{4})q([1-4])_", name)
    if m:
        month = int(m.group(2)) * 3
        return f"{m.group(1)}-{month:02d}-{31 if month in (3, 12) else 30}"
    return ""


def newest_zip_url(html: str, base: str = DATASETS_PAGE) -> str:
    """Newest data-set zip link on the page (never built from a URL pattern: the path moved once)."""
    links = [(_zip_end_date(h), h) for h in _ZIP_HREF.findall(html)]
    links = [(d, h) for d, h in links if d]
    if not links:
        raise sec_facts.SecError("no 13F data-set zip link found on the SEC page")
    href = max(links)[1]
    return urllib.request.urljoin(base, href)


def download(url: str, cache_dir: Path = CACHE_DIR) -> Path:
    """Stream the zip to the cache dir (kept when already present, since names carry the window)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / url.rsplit("/", 1)[-1]
    if dest.exists():
        return dest
    part = dest.with_suffix(".part")
    req = urllib.request.Request(
        url, headers={"User-Agent": sec_facts._contact(), "Accept-Encoding": "identity"}
    )
    with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    part.rename(dest)
    return dest


def fetch_newest_zip(cache_dir: Path = CACHE_DIR) -> Path:
    page = sec_facts.get_text(DATASETS_PAGE)
    return download(newest_zip_url(page), cache_dir)


# ---------------------------------------------------------------------------
# Streaming TSV reads
# ---------------------------------------------------------------------------


def _tsv(zf: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    member = next((n for n in zf.namelist() if n.upper().endswith(name.upper())), None)
    if member is None:
        raise sec_facts.SecError(f"{name} missing from 13F data set zip")
    with zf.open(member) as raw:
        yield from csv.DictReader(
            io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""),
            delimiter="\t",
            quoting=csv.QUOTE_NONE,
        )


def read_submissions(zf: zipfile.ZipFile) -> tuple[str, dict[str, dict]]:
    """(latest period, {accession: {cik, form, filed, period}}) for filings of that period."""
    subs: dict[str, dict] = {}
    for r in _tsv(zf, "SUBMISSION.tsv"):
        form = r.get("SUBMISSIONTYPE", "")
        period = parse_date(r.get("PERIODOFREPORT", ""))
        if form in ("13F-HR", "13F-HR/A") and period:
            subs[r["ACCESSION_NUMBER"]] = {
                "cik": int(r["CIK"]),
                "form": form,
                "filed": parse_date(r.get("FILING_DATE", "")),
                "period": period,
            }
    if not subs:
        raise sec_facts.SecError("no 13F-HR filings in data set SUBMISSION.tsv")
    # Most filings, not max(): a few filers report forward-dated or stray periods.
    counts = Counter(s["period"] for s in subs.values())
    latest = max(counts, key=lambda p: (counts[p], p))
    return latest, {a: s for a, s in subs.items() if s["period"] == latest}


def read_coverpages(zf: zipfile.ZipFile, accessions: set[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in _tsv(zf, "COVERPAGE.tsv"):
        acc = r["ACCESSION_NUMBER"]
        if acc in accessions:
            out[acc] = {
                "name": r.get("FILINGMANAGER_NAME", "").strip(),
                "amend_type": (r.get("AMENDMENTTYPE") or "").strip().upper() or None,
            }
    return out


def _to_int(raw: str) -> int | None:
    try:
        return int(float(raw.replace(",", "")))
    except ValueError:
        return None


def read_infotable(
    zf: zipfile.ZipFile, accessions: set[str]
) -> tuple[
    dict[str, float], dict[tuple[str, str], list[sec_13f_v2.InfoRow]], dict[str, str]
]:
    """One pass over INFOTABLE.

    Returns (value per CUSIP, rows per (accession, CUSIP), issuer name per CUSIP). Rows are summed
    per (accession, CUSIP) while streaming (options and PRN rows dropped here) so memory stays small.
    """
    totals: dict[str, float] = defaultdict(float)
    names: dict[str, str] = {}
    acc: dict[tuple[str, str], list[int | float]] = {}
    for r in _tsv(zf, "INFOTABLE.tsv"):
        a = r["ACCESSION_NUMBER"]
        if a not in accessions or r.get("PUTCALL", "").strip():
            continue
        if r.get("SSHPRNAMTTYPE", "").strip().upper() != "SH":
            continue
        cusip = r.get("CUSIP", "").strip().upper()
        shares, value = _to_int(r.get("SSHPRNAMT", "")), _to_int(r.get("VALUE", ""))
        if not cusip or not shares or value is None:
            continue
        cur = acc.setdefault((a, cusip), [0, 0])
        cur[0] += shares
        cur[1] += value
        totals[cusip] += value
        names.setdefault(cusip, r.get("NAMEOFISSUER", "").strip())
    rows = {
        k: [
            sec_13f_v2.InfoRow(
                k[1], names.get(k[1], ""), int(v[0]), float(v[1]), None, "SH"
            )
        ]
        for k, v in acc.items()
    }
    return dict(totals), rows, names


# ---------------------------------------------------------------------------
# Holders per ticker
# ---------------------------------------------------------------------------


def holdings_by_filer(
    subs: dict[str, dict],
    covers: dict[str, dict],
    rows: dict[tuple[str, str], list[sec_13f_v2.InfoRow]],
    period: str,
) -> dict[int, tuple[str, dict[str, sec_13f_v2.Holding]]]:
    """{cik: (manager name, {cusip: Holding})} after applying amendments (original, then /A by date)."""
    by_cik_acc: dict[int, dict[str, list[sec_13f_v2.InfoRow]]] = defaultdict(dict)
    for (a, _cusip), rs in rows.items():
        by_cik_acc[subs[a]["cik"]].setdefault(a, []).extend(rs)
    out: dict[int, tuple[str, dict[str, sec_13f_v2.Holding]]] = {}
    ciks = {s["cik"] for s in subs.values()}
    for cik in ciks:
        filings = []
        for a, s in subs.items():
            if s["cik"] != cik:
                continue
            ref = sec_13f_v2.FilingRef(a, s["form"], s["filed"], period)
            filings.append(
                (ref, covers.get(a, {}).get("amend_type"), by_cik_acc[cik].get(a, []))
            )
        merged, _warn = sec_13f_v2.apply_amendments(filings)
        holdings = sec_13f_v2.aggregate(merged, period)
        if holdings:
            name = next(
                (
                    covers[a]["name"]
                    for a in subs
                    if subs[a]["cik"] == cik and a in covers
                ),
                "",
            )
            out[cik] = (name, holdings)
    return out


def rank_cusips(totals: dict[str, float], limit: int = MAX_RESOLVE) -> list[str]:
    return [c for c, _ in sorted(totals.items(), key=lambda kv: -kv[1])[:limit]]


def build_holders(
    by_filer: dict[int, tuple[str, dict[str, sec_13f_v2.Holding]]],
    cusip_ticker: dict[str, str | None],
    universe: set[str],
    top_n: int = TOP_N,
) -> dict[str, dict]:
    """{ticker: {rows[{cik, name, shares, value}], filers}} for universe tickers.

    Two CUSIPs of one ticker are summed per filer. rows are the top_n filers by value.
    """
    per_ticker: dict[str, dict[int, dict]] = defaultdict(dict)
    for cik, (name, holdings) in by_filer.items():
        for cusip, h in holdings.items():
            t = cusip_ticker.get(cusip)
            if not t or t not in universe:
                continue
            e = per_ticker[t].setdefault(
                cik, {"cik": cik, "name": name, "shares": 0, "value": 0.0}
            )
            e["shares"] += h.shares
            e["value"] += h.value
    return {
        t: {
            "rows": sorted(holders.values(), key=lambda r: (-r["value"], r["cik"]))[
                :top_n
            ],
            "filers": len(holders),
        }
        for t, holders in sorted(per_ticker.items())
    }


def resolve_universe_cusips(
    totals: dict[str, float],
    names: dict[str, str],
    universe: set[str],
    *,
    limit: int = MAX_RESOLVE,
    resolve: Callable[..., openfigi.ResolveResult] = openfigi.resolve,
    chunk: int = 100,
    budget_s: float = 900.0,
) -> tuple[dict[str, str | None], list[str]]:
    """CUSIP -> ticker for the highest-value CUSIPs. Stops when every universe ticker is found,
    the limit is reached, or the time budget is spent. Returns (mapping, errors)."""
    mapping: dict[str, str | None] = {}
    errors: list[str] = []
    start = time.monotonic()
    ranked = rank_cusips(totals, limit)
    for i in range(0, len(ranked), chunk):
        if time.monotonic() - start > budget_s:
            errors.append(f"CUSIP resolution stopped at {i}/{len(ranked)}: time budget")
            break
        batch = {c: names.get(c, "") for c in ranked[i : i + chunk]}
        res = resolve(batch)
        mapping.update(res.mapping)
        errors.extend(res.errors)
        if universe <= {t for t in mapping.values() if t}:
            break
    return mapping, errors


def process_zip(
    zip_path: Path,
    universe: set[str],
    resolve: Callable[..., openfigi.ResolveResult] = openfigi.resolve,
) -> dict:
    """Parse the newest data set into {period, datasetFile, byTicker, errors}."""
    with zipfile.ZipFile(zip_path) as zf:
        period, subs = read_submissions(zf)
        covers = read_coverpages(zf, set(subs))
        totals, rows, names = read_infotable(zf, set(subs))
    # Resolve first (network), then aggregate per filer.
    mapping, errors = resolve_universe_cusips(totals, names, universe, resolve=resolve)
    by_filer = holdings_by_filer(subs, covers, rows, period)
    return {
        "period": period,
        "datasetFile": zip_path.name,
        "byTicker": build_holders(by_filer, mapping, universe),
        "errors": errors,
    }
