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



def fetch_sp500_batch_prices() -> dict[str, dict]:
    """
    Fetch comprehensive data for combined universe (S&P 500 + Dow + NASDAQ-100).

    Fetches:
    - Current prices (~10 seconds for ~516 tickers)
    - Market caps (~10 seconds)
    - 90-day price history for charts (~15-20 seconds)
    - Full fundamentals (P/E, dividend yield, beta, 52W high/low, etc.) (~60-90 seconds)

    Returns stock data with price history and fundamentals suitable for charts,
    heatmap, Key Metrics display, and overview displays.
    Includes index membership badges for each stock.
    """
    from adapters.yahoo import YahooAdapter
    from adapters.universe import get_universe_provider
    import time

    print("Fetching combined universe batch prices...")
    start = time.time()

    # Get combined universe (S&P 500 + Dow + NASDAQ-100, deduplicated)
    universe = get_universe_provider()
    universe_info = universe.get_universe()
    tickers = list(universe_info.keys())

    print(f"  Found {len(tickers)} tickers (S&P 500 + Dow + NASDAQ-100)")

    # Batch fetch prices
    yahoo = YahooAdapter()
    prices = yahoo.get_prices_batch(tickers)
    price_time = time.time() - start

    # Batch fetch market caps (threaded, ~10s for 500 tickers)
    print(f"  Fetched {len(prices)} prices in {price_time:.1f}s, fetching market caps...")
    cap_start = time.time()
    market_caps = yahoo.get_market_caps_batch(tickers)
    cap_time = time.time() - cap_start


    # Batch fetch fundamentals for ALL stocks (P/E, dividend yield, beta, 52W high/low, etc.)
    print(f"  Fetching fundamentals for {len(tickers)} stocks (this may take 60-90 seconds)...")
    fund_start = time.time()
    fundamentals = yahoo.get_fundamentals_batch(tickers)
    fund_time = time.time() - fund_start
    fund_found = sum(1 for v in fundamentals.values() if v and v.get("pe_trailing") is not None)
    print(f"  Fetched fundamentals for {fund_found}/{len(tickers)} stocks in {fund_time:.1f}s")
    if fund_found < len(tickers) * 0.5:
        print(f"!!! WARNING: only {fund_found}/{len(tickers)} fundamentals: Yahoo is likely throttling this runner", flush=True)

    # Merge with sector info, index membership, price history, and fundamentals
    result = {}
    for ticker, price_data in prices.items():
        info = universe_info.get(ticker)
        fund = fundamentals.get(ticker, {})

        result[ticker] = {
            "ticker": ticker,
            "companyName": info.name if info else ticker,
            "currentPrice": price_data["price"],
            "priceChange": price_data["change"],
            "priceChangePercent": price_data["change_percent"],
            "volume": price_data.get("volume"),
            "marketCap": market_caps.get(ticker) or fund.get("market_cap"),
            # Index membership badges (e.g., ["S&P 500", "Dow 30", "NASDAQ-100"])
            "indices": info.index_badges if info else [],
            # Full fundamentals for Key Metrics display
            "fundamentals": {
                "peTrailing": fund.get("pe_trailing"),
                "peForward": fund.get("pe_forward"),
                "pegRatio": fund.get("peg_ratio"),
                "priceToBook": fund.get("price_to_book"),
                "revenueGrowth": fund.get("revenue_growth"),
                "profitMargin": fund.get("profit_margin"),
                "dividendYield": fund.get("dividend_yield"),
                "beta": fund.get("beta"),
                "fiftyTwoWeekHigh": fund.get("fifty_two_week_high"),
                "fiftyTwoWeekLow": fund.get("fifty_two_week_low"),
                "avgVolume": fund.get("average_volume"),
            } if fund else None,
        }

    elapsed = time.time() - start
    caps_found = sum(1 for v in market_caps.values() if v is not None)
    print(f"  Fetched {len(result)} stocks ({caps_found} with market cap, {fund_found} with fundamentals) in {elapsed:.1f}s")

    return result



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

    # Stage-1 inputs stay in memory: Yahoo caps and growth are used for the screen, never written.
    sp500_prices = fetch_sp500_batch_prices()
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
