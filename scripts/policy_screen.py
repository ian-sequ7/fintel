"""
Run the policy screen (IPS rule 9: D1-D3 data checks, G1-G6 gates).

    PYTHONPATH=. python scripts/policy_screen.py MSFT LLY BLK     # screen specific tickers, print details
    PYTHONPATH=. python scripts/policy_screen.py --all            # full S&P funnel (Yahoo batch fetched in memory)
    PYTHONPATH=. python scripts/policy_screen.py --all --write    # ...and patch report.json (local preview)
"""

import json
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(project_root / ".env")

from orchestration.policy_screen import build_policy_screen, run_screen  # noqa: E402
from orchestration.public_report import public_policy_screen  # noqa: E402

REPORT = project_root / "frontend" / "src" / "data" / "report.json"


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--all" in sys.argv:
        from scripts.generate_frontend_data import fetch_sp500_batch_prices  # in memory only

        out = build_policy_screen(list(fetch_sp500_batch_prices().values()))
    else:
        out = run_screen([a.upper() for a in args])
    print(f"Stage 1: {out.get('stage1') or 'n/a'}")
    print(f"Counts: {out.get('counts')}")
    for r in out["rows"]:
        print(f"\n{r['ticker']}: {r['verdict']} - {r['reason']}")
        if args:  # detail view for named tickers
            for c in r["checks"]:
                print(f"  {c['code']} {c['result']:8s} {c['value']}  [{c['source']}, {c['as_of']}]")
            for n in r.get("notes", []) + r.get("errors", []):
                print(f"  note: {n}")
    if "--write" in sys.argv:
        report = json.loads(REPORT.read_text())
        report["policyScreen"] = public_policy_screen(out)
        REPORT.write_text(json.dumps(report, indent=2, default=str))
        print(f"\nWrote policyScreen to {REPORT.relative_to(project_root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
