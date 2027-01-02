"""
Download SEC's bulk companyfacts.zip (over 1 GB) and keep only universe CIKs in data/cache/sec_facts/.
Extracted files take a few GB.

Writes, and nothing else:
- the zip: --zip (default data/local/backtest/companyfacts.zip), via a temporary "<zip>.part"
- data/cache/sec_facts/CIK##########.json for every universe CIK and predecessor in the archive.
  This is the live screen's cache: existing files there are OVERWRITTEN, and count as fresh for it.

    .venv/bin/python scripts/fetch_companyfacts_bulk.py [--universe stage2] [--env-file PATH] [--zip PATH]

--universe stage2 takes the CIKs from universe_history's universe.json and writes to the Stage 2 facts
directory (backtest.stage2.FACTS_DIR) instead, leaving the live cache alone.

Needs FINTEL_SEC_CONTACT="Name email@example.com" in the environment or the env file.
"""

import argparse
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters import sec_facts as sf  # noqa: E402
from backtest import stage2  # noqa: E402

URL = "https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip"
UNIVERSE = ROOT / "config" / "universe.json"


def download(dest: Path) -> None:
    """Stream to disk (too large for sec_facts' in-memory getter), same User-Agent."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(URL, headers={"User-Agent": sf._contact(), "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
        expected = r.headers.get("Content-Length")
        shutil.copyfileobj(r, f, 1 << 20)
    size = part.stat().st_size
    if (expected and size != int(expected)) or not zipfile.is_zipfile(part):
        part.unlink()
        raise SystemExit(f"download incomplete or not a zip ({size} of {expected or 'unknown'} bytes); deleted {part}")
    part.replace(dest)


def universe_ciks(universe: str = "stage1", universe_dir: Path = stage2.UNIVERSE_DIR) -> set[int]:
    if universe == "stage2":
        entries = json.loads((universe_dir / "universe.json").read_text())["entries"]
        ciks = {int(e["cik"]) for e in entries}
    else:
        ciks = {int(t["cik"]) for t in json.loads(UNIVERSE.read_text())["tickers"] if t.get("cik")}
    return ciks | {old for c in ciks for old in sf.PREDECESSOR_CIKS.get(c, [])}


def extract(zip_path: Path, ciks: set[int], out: Path) -> tuple[int, int]:
    """(written, missing). Member names are built from our CIKs, never taken from the archive."""
    out.mkdir(parents=True, exist_ok=True)
    written = 0
    with zipfile.ZipFile(zip_path) as z:
        members = set(z.namelist())
        for cik in sorted(ciks):
            name = f"CIK{cik:010d}.json"
            if name in members:
                (out / name).write_bytes(z.read(name))
                written += 1
    return written, len(ciks) - written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--universe", choices=("stage1", "stage2"), default="stage1")
    ap.add_argument("--universe-data-dir", type=Path, default=stage2.UNIVERSE_DIR, help="stage2 only")
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env")
    ap.add_argument("--zip", type=Path, default=ROOT / "data" / "local" / "backtest" / "companyfacts.zip")
    a = ap.parse_args()
    from dotenv import load_dotenv

    load_dotenv(a.env_file.expanduser())
    if not a.zip.exists():
        sf._contact()  # fail before creating anything
        print(f"downloading {URL} ...")
        download(a.zip)
    elif not zipfile.is_zipfile(a.zip):
        raise SystemExit(f"{a.zip} exists but is not a valid zip; delete it and rerun")
    out = stage2.FACTS_DIR if a.universe == "stage2" else sf.CACHE_DIR
    written, missing = extract(a.zip, universe_ciks(a.universe, a.universe_data_dir.expanduser()), out)
    print(f"{written} companyfacts written to {out}; {missing} universe CIKs not in the archive")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
