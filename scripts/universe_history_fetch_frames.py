"""
Download the inputs of the universe build (run by the owner; needs FINTEL_SEC_CONTACT).

    .venv/bin/python scripts/universe_history_fetch_frames.py

SEC public-float frames, company_tickers.json, Tiingo's public ticker list (no key), and
ticker hints from the last filing of large filers the current ticker file cannot resolve.
Resumable: cached files are not downloaded again (--refresh re-downloads the lists).
"""

import json
import sys
import urllib.request
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(project_root / ".env")

from adapters import sec_facts  # noqa: E402
from universe_history import bridge, config, frames, sources  # noqa: E402

ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{name}"


def _download_frames(frames_dir: Path, refresh: bool) -> None:
    frames_dir.mkdir(parents=True, exist_ok=True)
    for period in frames.periods():
        path = frames_dir / f"{period}.json"
        if path.exists() and not refresh:
            continue
        try:
            text = sec_facts.get_text(frames.FRAME_URL.format(period=period))
            count = len(json.loads(text)["data"])
        except (sec_facts.SecError, json.JSONDecodeError, KeyError) as e:
            print(f"  {period}: skipped ({e})")
            continue
        path.write_text(text)
        print(f"  {period}: {count} filers")


def _hint(filer) -> dict:
    """Symbols named by the filer's two newest float filings."""
    hint = {"cover_symbols": [], "filing_symbols": []}
    for accn in filer.accns[:2]:
        base = {"cik": filer.cik, "accn": accn.replace("-", "")}
        index = json.loads(sec_facts.get_text(ARCHIVE.format(name="index.json", **base)))
        hint["filing_symbols"] = sources.filing_symbols(index)
        if any(i["name"] == "R1.htm" for i in index["directory"]["item"]):
            page = sec_facts.get_text(ARCHIVE.format(name="R1.htm", **base))
            hint["cover_symbols"] = sources.cover_symbols(page)
        if hint["cover_symbols"] or hint["filing_symbols"]:
            break
    return hint


def main() -> int:
    refresh = "--refresh" in sys.argv
    sec_facts._contact()  # fail before any download if the contact is missing
    data_dir = config.DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)

    _download_frames(data_dir / "frames", refresh)
    tickers = data_dir / "company_tickers.json"
    if refresh or not tickers.exists():
        tickers.write_text(sec_facts.get_text(sec_facts.TICKERS_URL))
    supported = data_dir / "supported_tickers.zip"
    if refresh or not supported.exists():
        req = urllib.request.Request(bridge.TIINGO_LIST_URL, headers={"User-Agent": "fintel"})
        with urllib.request.urlopen(req, timeout=120) as r:
            supported.write_bytes(r.read())

    filers, _ = frames.load_filers(data_dir / "frames")
    large = frames.prefilter(filers)
    listings = bridge.load_listings(supported)
    current = sources.load_current(data_dir)
    hints = sources.load_hints(data_dir)
    need = []
    for f in large:
        found = bridge.match(f, listings, current, {})
        if f.cik not in hints and not (found and found[0].accepted):
            need.append(f)
    print(f"Filers: {len(filers)}, large: {len(large)}, filing lookups needed: {len(need)}")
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
            path.write_text(json.dumps(hints))
            print(f"  lookups {n}/{len(need)}")
    path.write_text(json.dumps(hints))
    found = sum(1 for h in hints.values() if h["cover_symbols"] or h["filing_symbols"])
    print(f"Ticker hints: {found}/{len(hints)} filers; failed lookups (rerun to retry): {failed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
