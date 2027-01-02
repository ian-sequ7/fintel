"""
Download prices for matched tickers from Tiingo (run by the owner; needs FINTEL_TIINGO_KEY).

    .venv/bin/python scripts/universe_history_fetch_prices.py --dry-run
    .venv/bin/python scripts/universe_history_fetch_prices.py [--delisted-only] [--max-symbols 400]

Capped at --max-symbols unique symbols per run and per calendar month, and at 45 requests
per hour, so a full run takes hours. Stop it any time; rerunning resumes from the cache.
"""

import argparse
import json
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

from universe_history import config, crosscheck, prices, reconcile  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-symbols", type=int, default=config.MAX_SYMBOLS)
    parser.add_argument("--delisted-only", action="store_true")
    parser.add_argument(
        "--living-sample",
        type=int,
        metavar="N",
        help="delisted companies first, then only the N cross-check names among living ones",
    )
    parser.add_argument("--dry-run", action="store_true", help="count only, no network")
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="default: FINTEL_UNIVERSE_DATA_DIR, else data/local here",
    )
    args = parser.parse_args()
    data_dir = args.data_dir or config.DATA_DIR
    args.max_symbols = min(args.max_symbols, config.PLAN_SYMBOLS)
    universe = json.loads((data_dir / "universe.json").read_text())
    if args.living_sample:
        wanted = prices.targets(universe, delisted_only=True)
        wanted += crosscheck.sample(universe, args.living_sample)
    else:
        wanted = prices.targets(universe, args.delisted_only)
    todo = prices.pending(data_dir, wanted)
    run = min(len(todo), args.max_symbols)
    print(
        f"Symbols: {len(wanted)} wanted, {len(wanted) - len(todo)} cached, {len(todo)} left; "
        f"this run: up to {run} (about {run / config.MAX_PER_HOUR:.1f} h)"
    )
    if args.dry_run:
        return 0
    load_dotenv(project_root / ".env")
    prices.fetch(
        wanted,
        prices.key_from_env(),
        data_dir=data_dir,
        max_symbols=args.max_symbols,
        log=lambda m: print(m, flush=True),
    )
    print(f"Unmatched after fetch (rejected series): {reconcile.reconcile(data_dir)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
