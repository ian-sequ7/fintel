"""
Personal checks (IPS rule 9: D4 overlap, D5 sector cap, G7 fit). LOCAL ONLY.

    export FINTEL_PRIVATE_PORTFOLIO=/path/to/portfolio.yaml     # schema: config/portfolio.example.yaml
    PYTHONPATH=. python scripts/personal_checks.py              # candidates = PASS rows in report.json
    PYTHONPATH=. python scripts/personal_checks.py MSFT LLY     # specific tickers

Prints a table and writes data/private/personal_checks.json (gitignored). Results are never
written to report.json or anything under frontend/.
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(project_root / ".env")

from domain.personal_checks import (  # noqa: E402
    Candidate,
    Portfolio,
    d4_overlap,
    d4_peers,
    d5_sector_cap,
    g7_fit,
    parse_portfolio,
    returns_from_prices,
)

ENV_VAR = "FINTEL_PRIVATE_PORTFOLIO"
REPORT = project_root / "frontend" / "src" / "data" / "report.json"
OUT = project_root / "data" / "private" / "personal_checks.json"


def _load_portfolio() -> Portfolio:
    import yaml

    path = os.environ.get(ENV_VAR, "").strip()
    if not path:
        raise SystemExit(
            f"{ENV_VAR} is not set. Point it at your private portfolio YAML "
            "(schema: config/portfolio.example.yaml). Nothing was computed."
        )
    p = Path(path).expanduser()
    if not p.is_file():
        raise SystemExit(f"{ENV_VAR}={path} does not exist or is not a file.")
    return parse_portfolio(yaml.safe_load(p.read_text()) or {})


def _default_candidates() -> list[str]:
    rows = json.loads(REPORT.read_text()).get("policyScreen", {}).get("rows", [])
    return [r["ticker"] for r in rows if r.get("verdict") == "PASS"]


def _weekly_returns(ticker: str) -> dict[date, float]:
    import yfinance as yf

    h = yf.Ticker(ticker).history(period="5y", interval="1wk", auto_adjust=True)["Close"].dropna()
    return returns_from_prices({ts.date(): float(v) for ts, v in h.items()})


def _candidate_info(ticker: str) -> Candidate:
    import yfinance as yf

    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}
    return Candidate(ticker, info.get("sector"), info.get("industry"))


def main() -> int:
    p = _load_portfolio()
    tickers = [a.upper() for a in sys.argv[1:] if not a.startswith("--")] or _default_candidates()
    if not tickers:
        raise SystemExit("No candidates: pass tickers or run the policy screen first (PASS rows in report.json).")
    cache: dict[str, dict[date, float]] = {}

    def rets(t: str) -> dict[date, float]:
        if t not in cache:
            try:
                cache[t] = _weekly_returns(t)
            except Exception:
                cache[t] = {}
        return cache[t]

    results = []
    print(f"{'Ticker':8s} {'D4':14s} {'D5':8s} {'G7':8s} detail")
    for t in tickers:
        c = _candidate_info(t)
        series = {x: rets(x) for x in [t, *d4_peers(p, t)]}
        checks = [d4_overlap(p, t, series), d5_sector_cap(p, c), g7_fit(p, c)]
        results.append({"ticker": t, "sector": c.sector, "industry": c.industry, "checks": [vars(x) for x in checks]})
        d4, d5, g7 = checks
        print(f"{t:8s} {d4.result:14s} {d5.result:8s} {g7.result:8s}")
        for x in checks:
            print(f"           {x.code}: {x.detail}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"generated": date.today().isoformat(), "results": results}, indent=2, default=str))
    print(f"\nWrote {OUT.relative_to(project_root)} (gitignored, private)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
