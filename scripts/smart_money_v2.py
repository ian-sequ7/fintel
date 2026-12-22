"""Live run of the Smart Money v2 builder; prints a summary (no files written except the CUSIP cache)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
load_dotenv(root / ".env")

from orchestration.smart_money_v2 import build_smart_money_v2  # noqa: E402


def main() -> None:
    t0 = time.time()
    sm = build_smart_money_v2()
    print(f"built in {time.time() - t0:.1f}s, latestPeriod={sm['latestPeriod']}, coverage={sm['coverage']}")
    for f in sm["funds"]:
        top = ", ".join(f"{p['ticker']} {p['weightPct']:.1f}%" for p in f["positions"][:5])
        print(
            f"{f['name']:<24} {f['period']} prev={f['prevPeriod']} stale={f['stale']} "
            f"n={len(f['positions'])} top10={f['top10WeightPct']:.1f}% | {top}"
        )
    c = sm["congress"]
    print("NANC:", c["nanc"] and (c["nanc"]["asOf"], len(c["nanc"]["holdings"])), "KRUZ:", c["kruz"])
    print("note:", c["note"])
    print("tickers in byTicker:", len(sm["byTicker"]))
    print("errors:", json.dumps(sm["errors"], indent=1))


if __name__ == "__main__":
    main()
