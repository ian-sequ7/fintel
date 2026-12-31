"""
Build the universe from the cached downloads (offline).

    .venv/bin/python scripts/universe_history_build.py [--threshold-bn 5]

Writes data/local/universe_history/universe.json and review.csv. To accept or reject a
match, add a row to overrides.csv there (columns cik,ticker) and build again.
"""

import argparse
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from universe_history import build, config  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--threshold-bn", type=float, default=config.FLOAT_THRESHOLD / 1e9
    )
    args = parser.parse_args()
    print(build.summarize(build.build(threshold=args.threshold_bn * 1e9)))
    print(f"Review file: {config.DATA_DIR / 'review.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
