"""
Personal checks (IPS rule 9: D4 overlap, D5 sector cap, G7 fit). LOCAL ONLY.

    export FINTEL_PRIVATE_PORTFOLIO=/path/to/portfolio.yaml     # schema: config/portfolio.example.yaml
    PYTHONPATH=. python scripts/personal_checks.py              # candidates = PASS rows in report.json
    PYTHONPATH=. python scripts/personal_checks.py MSFT LLY     # specific tickers
    PYTHONPATH=. python scripts/personal_checks.py --json-per-ticker MSFT LLY

Prints a table and writes data/private/personal_checks.json (gitignored). With
--json-per-ticker it also writes data/private/fit/{T}.json (percentages, no dollar amounts),
the same payload the local sidecar serves at /fit/{T}. Results are never written to
report.json or anything under frontend/.
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(project_root / ".env")

from domain.personal_checks import (  # noqa: E402
    Portfolio,
    d4_overlap,
    d4_peers,
    d5_sector_cap,
    g7_fit,
)
from services.personal_fit import (  # noqa: E402
    ENV_VAR,
    PortfolioNotConfigured,
    candidate_info,
    compute_fit,
    load_portfolio,
    weekly_returns,
)

REPORT = project_root / "frontend" / "src" / "data" / "report.json"
OUT = project_root / "data" / "private" / "personal_checks.json"
FIT_DIR = project_root / "data" / "private" / "fit"
TICKER_RE = re.compile(r"[A-Z0-9.\-]{1,10}")


def _load_portfolio() -> Portfolio:
    try:
        return load_portfolio()
    except PortfolioNotConfigured as e:
        raise SystemExit(f"{e}. Point {ENV_VAR} at your private portfolio YAML "
                         "(schema: config/portfolio.example.yaml). Nothing was computed.")


def _default_candidates() -> list[str]:
    rows = json.loads(REPORT.read_text()).get("policyScreen", {}).get("rows", [])
    return [r["ticker"] for r in rows if r.get("verdict") == "PASS"]


def main() -> int:
    p = _load_portfolio()
    per_ticker = "--json-per-ticker" in sys.argv[1:]
    tickers = [a.upper() for a in sys.argv[1:] if not a.startswith("--")] or _default_candidates()
    bad = [t for t in tickers if not TICKER_RE.fullmatch(t)]
    if bad:  # tickers become file names under data/private/fit/
        raise SystemExit(f"Invalid ticker(s): {', '.join(map(repr, bad))}")
    if not tickers:
        raise SystemExit("No candidates: pass tickers or run the policy screen first (PASS rows in report.json).")
    import yfinance as yf

    cache: dict[str, dict[date, float]] = {}

    def rets(t: str) -> dict[date, float]:
        if t not in cache:
            try:
                cache[t] = weekly_returns(yf, t)
            except Exception:
                cache[t] = {}
        return cache[t]

    results = []
    print(f"{'Ticker':8s} {'D4':14s} {'D5':8s} {'G7':8s} detail")
    for t in tickers:
        c = candidate_info(yf, t)
        series = {x: rets(x) for x in [t, *d4_peers(p, t)]}
        checks = [d4_overlap(p, t, series), d5_sector_cap(p, c), g7_fit(p, c)]
        results.append({"ticker": t, "sector": c.sector, "industry": c.industry, "checks": [vars(x) for x in checks]})
        d4, d5, g7 = checks
        print(f"{t:8s} {d4.result:14s} {d5.result:8s} {g7.result:8s}")
        for x in checks:
            print(f"           {x.code}: {x.detail}")
    if per_ticker:
        FIT_DIR.mkdir(parents=True, exist_ok=True)
        for t in tickers:
            (FIT_DIR / f"{t}.json").write_text(json.dumps(compute_fit(p, t, yf, cache), indent=2))
        print(f"Wrote {len(tickers)} file(s) under {FIT_DIR.relative_to(project_root)}/ (gitignored, private)")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"generated": date.today().isoformat(), "results": results}, indent=2, default=str))
    print(f"\nWrote {OUT.relative_to(project_root)} (gitignored, private)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
