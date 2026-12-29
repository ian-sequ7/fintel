#!/usr/bin/env python3
"""
Generate the public report (frontend/src/data/report.json) and SEC shards.

Public mode only commits verdicts, ranks, reasons and SEC values. Yahoo, Finnhub and Tiingo
data (prices, caps, fundamentals, news) is used in memory for the screen and never written.
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Load environment variables from .env BEFORE any other imports
from dotenv import load_dotenv
load_dotenv(project_root / ".env")

from orchestration.macro_alarm import build_macro_alarm  # noqa: E402
from orchestration.policy_screen import build_policy_screen  # noqa: E402
from orchestration.public_report import guard_degraded, public_macro_alarm, public_policy_screen  # noqa: E402
from orchestration.smart_money_v2 import build_smart_money_v2  # noqa: E402
from orchestration.universe_builder import ensure_universe  # noqa: E402

from config import reload_settings
reload_settings()

from domain import Trend
from orchestration.macro_fetch import fetch_macro


def map_trend(trend: Trend) -> str:
    """Map domain Trend to frontend trend type."""
    return {
        Trend.RISING: "up",
        Trend.FALLING: "down",
        Trend.STABLE: "flat",
    }.get(trend, "flat")


def indicator_to_frontend(ind) -> dict:
    """Convert MacroIndicator to frontend format."""
    return {
        "id": ind.series_id or ind.name.lower().replace(" ", "_"),
        "name": ind.name,
        "value": round(ind.current_value, 2) if ind.current_value else 0,
        "previousValue": round(ind.previous_value, 2) if ind.previous_value else None,
        "unit": ind.unit or "",
        "trend": map_trend(ind.trend),
        "source": "FRED",
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "description": f"{ind.name} indicator",
    }



def risk_to_frontend(risk) -> dict:
    """Convert Risk to frontend MacroRisk format."""
    severity = "low"
    if risk.severity >= 0.7:
        severity = "high"
    elif risk.severity >= 0.4:
        severity = "medium"

    return {
        "id": risk.name.lower().replace(" ", "_"),
        "name": risk.name,
        "severity": severity,
        "description": risk.description,
        "affectedSectors": ["technology", "finance"],  # Default affected sectors
        "likelihood": round(risk.probability, 2),
        "potentialImpact": f"Risk score: {risk.risk_score:.0%}",
    }



def fetch_universe_stocks() -> dict[str, dict]:
    """Stage-1 input: S&P 500 + Dow + NASDAQ-100 names, with NO Yahoo calls.

    Stage 1 used to fetch prices, market caps and fundamentals for ~516 names (~1000 per-ticker
    Yahoo calls) before stage 2 even started, burning the budget Yahoo gives a CI runner. It now
    needs none: revenue growth comes from SEC frames, and every name in config/universe.json is
    already >= $10B when the universe is built (stage 2 re-checks D1 with live data). An absent
    market cap means "unknown: keep" in stage1_from_all_stocks."""
    from adapters.universe import get_universe_provider

    print("Loading index constituents (no Yahoo)...")
    info = get_universe_provider().get_universe()
    print(f"  {len(info)} tickers (S&P 500 + Dow + NASDAQ-100)")
    return {
        t: {"ticker": t, "companyName": i.name, "indices": i.index_badges}
        for t, i in info.items()
    }



def load_previous_policy_screen(path: Path) -> dict | None:
    """The last committed (already sanitized) policy screen, or None if unreadable."""
    try:
        return json.loads(path.read_text()).get("policyScreen")
    except (OSError, ValueError):
        return None


def generate_report_json(
    macro_indicators, macro_risks, policy_screen: dict, previous_screen: dict | None = None
) -> dict:
    """Public report: FRED macro, the sanitized policy screen, and (set by main) smart money v2."""
    now = datetime.now(timezone.utc).isoformat()
    public = guard_degraded(public_policy_screen(policy_screen), previous_screen)
    health = public.get("health") or {}
    if health.get("degraded"):
        print(
            f"!!! POLICY SCREEN DEGRADED: {health.get('yahooFailures')}/{health.get('total')} rows lack Yahoo inputs; "
            f"kept {health.get('keptPrevious')} previous rows. Do not trust this run's verdicts.",
            flush=True,
        )
    return {
        "generatedAt": now,
        "version": "2.0.0",
        "policyScreen": public,
        "macro": {
            "indicators": [indicator_to_frontend(i) for i in macro_indicators],
            "risks": [risk_to_frontend(r) for r in macro_risks],
            "lastUpdated": now,
            # Macro alarm (rule C): never raises, returns status UNKNOWN on failure
            "ruleC": public_macro_alarm(build_macro_alarm()),
        },
    }


SHARDS_DEADLINE_S = 48 * 60  # script-relative; leaves ~12 min of the 60 for checkout/commit


def main():
    parser = argparse.ArgumentParser(description="Generate frontend data")
    parser.add_argument(
        "--sec-shards",
        action="store_true",
        help="also write frontend/public/data/sec/{TICKER}.json (SEC Form 4, 13F holders, statements)",
    )
    args = parser.parse_args()
    run_start = time.monotonic()
    from adapters import sec_form4

    sec_form4.enable_run_cache()  # insider context and SEC shards share Form 4 fetches
    print("Fetching FRED macro indicators...")
    try:
        macro_indicators, macro_risks = fetch_macro()
    except Exception as e:  # a FRED outage must not block the policy screen
        print(f"  FRED failed, publishing empty macro: {e}")
        macro_indicators, macro_risks = [], []
    print(f"Collected {len(macro_indicators)} macro indicators")

    # Stage 1 uses SEC growth only (no Yahoo before stage 2).
    sp500_prices = fetch_universe_stocks()
    universe = ensure_universe(allow_fallback=False)  # fallback takes minutes: not in CI
    universe_tickers = [t["ticker"] for t in universe["tickers"]] if universe else None
    policy_screen = build_policy_screen(list(sp500_prices.values()), universe_tickers)

    output_path = project_root / "frontend" / "src" / "data" / "report.json"
    previous_screen = load_previous_policy_screen(output_path)
    report = generate_report_json(macro_indicators, macro_risks, policy_screen, previous_screen)
    print("\nBuilding Smart Money v2...")
    report["smartMoneyV2"] = build_smart_money_v2()
    sm_v2 = report["smartMoneyV2"]
    print(f"  {len(sm_v2['funds'])} funds, {len(sm_v2['byTicker'])} tickers, {len(sm_v2['errors'])} errors")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"\nWrote report to {output_path}")

    if args.sec_shards:
        from orchestration.sec_shards import build_shards

        print("\nBuilding SEC shards...")
        shard_universe = sorted(universe_tickers or []) or sorted(sp500_prices)
        # Last step, after report.json is written: a timeout here must not cost the refreshed data.
        res = build_shards(
            shard_universe,
            policy_rows=policy_screen.get("rows"),
            deadline=run_start + SHARDS_DEADLINE_S,
        )
        print(f"  {res['written']} written, {res['unchanged']} unchanged, {len(res['errors'])} errors")
        for err in res["errors"][:10]:
            print(f"  - {err}")


if __name__ == "__main__":
    main()
