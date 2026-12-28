"""
Print the macro alarm (rule C) status. Optional: patch it into report.json.

    PYTHONPATH=. python scripts/macro_alarm.py            # print only
    PYTHONPATH=. python scripts/macro_alarm.py --write    # also update frontend report.json
"""

import json
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(project_root / ".env")

from orchestration.macro_alarm import build_macro_alarm  # noqa: E402
from orchestration.public_report import public_macro_alarm  # noqa: E402

REPORT = project_root / "frontend" / "src" / "data" / "report.json"


def main() -> int:
    alarm = build_macro_alarm()
    print(f"Macro alarm: {alarm['status']}  (rule C fired: {alarm['rule_c_fired']})")
    for s in alarm["signals"] + alarm["warnings"]:
        mark = "FIRED" if s["fired"] else "ok"
        print(
            f"  [{mark:5s}] {s['name']}: {s['value']} (threshold {s['threshold']}, as of {s['as_of']}) {s.get('note', '')}"
        )
    for m in alarm.get("missing", []):
        print(f"  [MISSING] {m}")
    for e in alarm.get("errors", []):
        print(f"  [ERROR] {e}")
    if "--write" in sys.argv:
        report = json.loads(REPORT.read_text())
        report.setdefault("macro", {})["ruleC"] = public_macro_alarm(alarm)
        REPORT.write_text(json.dumps(report, indent=2))
        print(f"Wrote macro.ruleC to {REPORT.relative_to(project_root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
