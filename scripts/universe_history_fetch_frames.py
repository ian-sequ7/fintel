"""
Download the inputs of the universe build (run by the owner; needs FINTEL_SEC_CONTACT).

    .venv/bin/python scripts/universe_history_fetch_frames.py

SEC public-float and total-assets frames, submissions of unresolved large filers, EDGAR filing indexes (filing dates), company_tickers.json, Tiingo's public ticker list (no key), and
ticker hints from the last filing of large filers the current ticker file cannot resolve.
Resumable: cached files are not downloaded again (--refresh re-downloads the lists).
"""

import argparse
import datetime as dt
import http.client
import json
import sys
import urllib.request
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

from adapters import sec_facts  # noqa: E402
from universe_history import bridge, config, frames, sources  # noqa: E402
from universe_history.files import write_atomic  # noqa: E402

INDEX_URL = "https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/xbrl.idx"
INDEX_SETTLE_DAYS = 5
SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{name}"


def _download_frames(frames_dir: Path, url: str, refresh: bool) -> list[str]:
    """Returns the periods that failed."""
    failed = []
    for period in frames.periods():
        path = frames_dir / f"{period}.json"
        if path.exists() and not refresh:
            continue
        try:
            text = sec_facts.get_text(url.format(period=period))
            count = len(json.loads(text)["data"])
        except (sec_facts.SecError, json.JSONDecodeError, KeyError) as e:
            print(f"  {period}: FAILED ({e})")
            failed.append(period)
            continue
        write_atomic(path, text)
        print(f"  {period}: {count} filers")
    return failed


def _index_complete(path: Path, year: int, quarter: int) -> bool:
    """A cached index is final only if written after the quarter closed, with filings settled."""
    if not path.exists():
        return False
    next_quarter = dt.date(year + quarter // 4, quarter % 4 * 3 + 1, 1)
    settled = next_quarter - dt.timedelta(days=1) + dt.timedelta(days=INDEX_SETTLE_DAYS)
    return dt.date.fromtimestamp(path.stat().st_mtime) > settled


def _download_index(index_dir: Path, today: dt.date, refresh: bool) -> list[str]:
    """Quarterly filing indexes since the first float year. Returns the quarters that failed."""
    failed = []
    now = (today.year, (today.month - 1) // 3 + 1)
    for year in range(config.YEARS.start, today.year + 1):
        for quarter in range(1, 5):
            path = index_dir / f"{year}Q{quarter}.idx"
            if (year, quarter) > now or (
                not refresh and _index_complete(path, year, quarter)
            ):
                continue
            if (year, quarter) == now and today < dt.date(year, quarter * 3 - 2, 4):
                continue  # SEC has not published the new quarter's index yet
            try:
                text = sec_facts.get_text(INDEX_URL.format(year=year, quarter=quarter))
                if not sources.parse_index(text):
                    raise ValueError("no filing rows")
            except (sec_facts.SecError, ValueError) as e:
                print(f"  index {path.stem}: FAILED ({e})")
                failed.append(path.stem)
                continue
            write_atomic(path, text)
    return failed


def _hint(filer) -> dict:
    """Symbols named by the filer's two newest float filings."""
    hint = {"cover_symbols": [], "filing_symbols": []}
    for accn in filer.accns[:2]:
        base = {"cik": filer.cik, "accn": accn.replace("-", "")}
        index = json.loads(
            sec_facts.get_text(ARCHIVE.format(name="index.json", **base))
        )
        hint["filing_symbols"] = sources.filing_symbols(index)
        if any(i["name"] == "R1.htm" for i in index["directory"]["item"]):
            page = sec_facts.get_text(ARCHIVE.format(name="R1.htm", **base))
            hint["cover_symbols"] = sources.cover_symbols(page)
        if hint["cover_symbols"] or hint["filing_symbols"]:
            break
    return hint


def _evidence(cik: int, older_pages: bool) -> dict:
    submissions = json.loads(
        sec_facts.get_text(SUBMISSIONS_URL.format(name=f"CIK{cik:010d}.json"))
    )
    pages = submissions["filings"].get("files", []) if older_pages else []
    older = [
        json.loads(sec_facts.get_text(SUBMISSIONS_URL.format(name=p["name"])))
        for p in pages
    ]
    return {**sources.evidence(submissions, older), "complete": older_pages}


def _download_evidence(
    data_dir: Path, need: list, unresolved: set[int], refresh: bool
) -> int:
    """Fund SIC codes for every large filer, plus full filing history for unresolved ones.

    Returns the number of filers that failed.
    """
    todo = []
    for f in need:
        path = data_dir / "submissions" / f"{f.cik}.json"
        cached = json.loads(path.read_text()) if path.exists() else {}
        # unresolved filers need the full history, and former names where they have any
        outdated = not cached.get("complete", True) or (
            bool(cached.get("renames")) and "former_names" not in cached
        )
        if refresh or not cached or (outdated and f.cik in unresolved):
            todo.append(f)
    print(f"Submissions to download: {len(todo)}")
    failed = 0
    for n, f in enumerate(todo, 1):
        try:
            found = _evidence(f.cik, f.cik in unresolved)
        except (sec_facts.SecError, json.JSONDecodeError, KeyError) as e:
            failed += 1
            print(f"  CIK {f.cik}: {e}")
            continue
        write_atomic(data_dir / "submissions" / f"{f.cik}.json", json.dumps(found))
        if n % 100 == 0:
            print(f"  submissions {n}/{len(todo)}")
    return failed


def main() -> int:
    load_dotenv(project_root / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="default: FINTEL_UNIVERSE_DATA_DIR, else data/local here",
    )
    args = parser.parse_args()
    refresh = args.refresh
    sec_facts._contact()  # fail before any download if the contact is missing
    data_dir = args.data_dir or config.DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)

    bad_frames = _download_frames(data_dir / "frames", frames.FRAME_URL, refresh)
    bad_assets = _download_frames(data_dir / "assets", frames.ASSETS_URL, refresh)
    bad_index = _download_index(data_dir / "index", dt.date.today(), refresh)
    tickers = data_dir / "company_tickers.json"
    if refresh or not tickers.exists():
        write_atomic(tickers, sec_facts.get_text(sec_facts.TICKERS_URL))
    supported = data_dir / "supported_tickers.zip"
    if refresh or not supported.exists():
        req = urllib.request.Request(
            bridge.TIINGO_LIST_URL, headers={"User-Agent": "fintel"}
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                write_atomic(supported, r.read())
        except (OSError, http.client.HTTPException) as e:
            print(f"Tiingo ticker list download failed ({type(e).__name__}); rerun")
            return 1

    filers, _ = frames.load_filers(
        data_dir / "frames", frames.load_assets(data_dir / "assets")
    )
    large = frames.prefilter(filers)
    listings = bridge.load_listings(supported)
    current = sources.load_current(data_dir)
    hints = sources.load_hints(data_dir)
    unresolved = []
    for f in large:
        found = bridge.match(f, listings, current, {})
        if not (found and found[0].accepted):
            unresolved.append(f)
    need = [f for f in unresolved if f.cik not in hints]
    print(
        f"Filers: {len(filers)}, large: {len(large)}, filing lookups needed: {len(need)}"
    )
    path = data_dir / "cover_hints.json"
    failed = 0
    for n, f in enumerate(need, 1):
        try:
            hints[f.cik] = _hint(f)
        except (sec_facts.SecError, json.JSONDecodeError, KeyError) as e:
            failed += 1
            print(f"  CIK {f.cik}: {e}")
            continue
        if n % 25 == 0 or n == len(need):
            write_atomic(path, json.dumps(hints))
            print(f"  lookups {n}/{len(need)}")
    write_atomic(path, json.dumps(hints))
    found = sum(1 for h in hints.values() if h["cover_symbols"] or h["filing_symbols"])
    print(
        f"Ticker hints: {found}/{len(hints)} filers; failed lookups (rerun to retry): {failed}"
    )
    failed += _download_evidence(data_dir, large, {f.cik for f in unresolved}, refresh)
    if bad_assets:
        print(f"FAILED asset frames: {bad_assets}. Rerun.")
    if bad_frames or bad_index:
        print(
            f"FAILED frames: {bad_frames or 'none'}; index quarters: {bad_index or 'none'}. Rerun."
        )
    return 1 if bad_frames or bad_assets or bad_index or failed else 0


if __name__ == "__main__":
    sys.exit(main())
