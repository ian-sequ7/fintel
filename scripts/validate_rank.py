"""
Compare the long-term rank against a reference run (the Dec 2026 rank.csv).

    PYTHONPATH=. python scripts/validate_rank.py /path/to/rank.csv

Ranks the tickers listed in the CSV as one set, prints reference vs this implementation
per metric, the score difference and both orderings. The CSV is read, never copied.
"""

import csv
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(project_root / ".env")

from domain.longterm_rank import WEIGHTS  # noqa: E402
from orchestration.longterm_rank import rank_tickers  # noqa: E402


def _num(s: str) -> float | None:
    return float(s) if s not in ("", "nan") else None


def _fmt(v: float | None) -> str:
    return "  nan" if v is None else f"{v:6.1f}" if abs(v) >= 10 else f"{v:6.2f}"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    with open(sys.argv[1], newline="") as f:
        ref = {r["ticker"]: r for r in csv.DictReader(f)}
    mine = rank_tickers(list(ref))
    print("metric / ticker: reference | ours | diff   (src = ours)")
    for t in ref:
        print(f"\n{t}  [{mine[t]['rankSource']}]  " + "; ".join(mine[t]["rankNotes"]))
        for m in WEIGHTS:
            a, b = _num(ref[t].get(m, "")), mine[t]["rankMetrics"].get(m)
            d = "" if a is None or b is None else f"{b - a:+.2f}"
            flag = "" if d and abs(float(d)) < 0.051 else "  <-- differs" if d else "  (missing)"
            print(f"  {m:18s} {_fmt(a)} | {_fmt(b)} | {d:>7s}{flag}")
    print("\nticker   ref_score  our_score   diff   ref_rank  our_rank")
    ref_order = sorted(ref, key=lambda t: -float(ref[t]["score"]))
    ref_rank = {t: i + 1 for i, t in enumerate(ref_order)}
    for t in sorted(ref, key=lambda t: mine[t]["rank"]):
        rs, ms = float(ref[t]["score"]), mine[t]["rankScore"]
        print(f"{t:8s} {rs:9.1f} {ms:10.1f} {ms - rs:+6.1f} {ref_rank[t]:9d} {mine[t]['rank']:9d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
