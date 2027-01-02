"""
Download Yahoo prices for companies that are still listed (run by the owner; no key).

    .venv/bin/python scripts/universe_history_fetch_yahoo.py [--refresh]

Cached under data/local/universe_history/prices_yahoo/ (never committed). Rerun to resume.
"""

import argparse
import json
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from universe_history import config, reconcile, yahoo  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="default: FINTEL_UNIVERSE_DATA_DIR, else data/local here",
    )
    args = parser.parse_args()
    data_dir = args.data_dir or config.DATA_DIR
    universe = json.loads((data_dir / "universe.json").read_text())
    wanted = yahoo.living(universe)
    print(f"Living companies with a ticker: {len(wanted)}")
    failed = yahoo.fetch(
        wanted, data_dir, refresh=args.refresh, log=lambda m: print(m, flush=True)
    )
    print(f"Unmatched after fetch (rejected series): {reconcile.reconcile(data_dir)}")
    print(f"Failed (rerun to retry): {len(failed)} {' '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
