"""
Check Yahoo against Tiingo on a sample of living companies (run by the owner).

    .venv/bin/python scripts/universe_history_crosscheck.py [--sample 60] [--offline]

Fetches both sources for the sample (Tiingo through the quota ledger, after any delisted
symbol still waiting), compares them and exits nonzero over the pre-set tolerance.
"""

import argparse
import json
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

from universe_history import config, crosscheck, prices, reconcile, yahoo  # noqa: E402
from universe_history.files import write_atomic  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=int, default=config.CROSSCHECK_SAMPLE)
    parser.add_argument(
        "--offline", action="store_true", help="compare cached series only"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="default: FINTEL_UNIVERSE_DATA_DIR, else data/local here",
    )
    args = parser.parse_args()
    data_dir = args.data_dir or config.DATA_DIR
    universe = json.loads((data_dir / "universe.json").read_text())
    sampled = crosscheck.sample(universe, args.sample)
    if not args.offline:
        load_dotenv(project_root / ".env")
        log = lambda m: print(m, flush=True)  # noqa: E731
        yahoo.fetch(sampled, data_dir, log=log)
        # delisted symbols first: they have no other source
        wanted = prices.targets(universe, delisted_only=True) + sampled
        prices.fetch(wanted, prices.key_from_env(), data_dir, log=log)
    report = crosscheck.run(data_dir, sampled)
    write_atomic(data_dir / "crosscheck.json", json.dumps(report, indent=1))
    print(crosscheck.summarize(report))
    reconcile.reconcile(data_dir)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
