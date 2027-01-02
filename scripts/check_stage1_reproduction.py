"""
Check that the current code reproduces the frozen Stage 1 outputs byte for byte.

    .venv/bin/python scripts/check_stage1_reproduction.py [--record]

Runs backtest.run and backtest.select on the Stage 1 universe (config/universe.json) from the local
caches and compares sha256 values with docs/stage1_reproduction.sha256. Required before any Stage 2
run (docs/preregistration.md). --record rewrites the reference and is only for freezing it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backtest import pins, run, select  # noqa: E402

REFERENCE = ROOT / "docs" / "stage1_reproduction.sha256"
OUT = run.LOCAL / "backtest" / "reproduction"
OUTPUTS = (
    "panel.csv", "per_year.csv", "summary.csv", "coverage.csv", "log.csv", "report.md",
    "select_report.md", "select_picks.csv", "select_yearly.csv", "select_oos.csv", "select_delistings.csv",
)  # fmt: skip


def read_reference(path: Path) -> dict[str, str]:
    return {name: digest for digest, name in (line.split("  ", 1) for line in path.read_text().splitlines())}


def differences(expected: dict[str, str], got: dict[str, str]) -> list[str]:
    return [name for name in sorted(expected.keys() | got.keys()) if expected.get(name) != got.get(name)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args(argv)
    run.main(["--out", str(OUT)])
    select.main(["--stage1", str(OUT)])
    inputs = json.loads((OUT / "input_manifest.json").read_text())["inputs"]
    # the universe_history files are Stage 2 inputs: they do not affect this check
    got = {f"input {k}": v for k, v in inputs.items() if not k.startswith("universe_history")}
    got |= {f"output {name}": pins.sha256(OUT / name) for name in OUTPUTS}
    if a.record:
        REFERENCE.write_text("".join(f"{digest}  {name}\n" for name, digest in got.items()))
        print(f"recorded {len(got)} values in {REFERENCE}")
        return 0
    bad = differences(read_reference(REFERENCE), got)
    for name in bad:
        print(f"DIFFERS: {name}")
    if any(name.startswith("input ") for name in bad):
        print("the inputs differ from the frozen ones, so output differences say nothing about the code")
    print("FAILED" if bad else f"OK: {len(got)} inputs and outputs identical")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
