"""
Download Alpha Vantage's delisted-symbol list (run by the owner; needs FINTEL_ALPHAVANTAGE_KEY).

    .venv/bin/python scripts/universe_history_fetch_av.py [--date 2014-07-10 ...] [--refresh]

One request per list, at most 10 per run (the free limit is about 25 a day).
"""

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

from universe_history import alphavantage, config  # noqa: E402


def _date(value: str) -> str:
    if dt.date.fromisoformat(value) <= dt.date(2010, 1, 1):
        raise argparse.ArgumentTypeError("date must be after 2010-01-01")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date", action="append", type=_date, help="list as of this day"
    )
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="default: FINTEL_UNIVERSE_DATA_DIR, else data/local here",
    )
    args = parser.parse_args()
    data_dir = args.data_dir or config.DATA_DIR
    load_dotenv(project_root / ".env")
    key = os.environ.get("FINTEL_ALPHAVANTAGE_KEY", "").strip()
    if not key:
        print("FINTEL_ALPHAVANTAGE_KEY not set")
        return 1
    failed = alphavantage.fetch(
        [None, *(args.date or [])], key, data_dir / "av", args.refresh
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
