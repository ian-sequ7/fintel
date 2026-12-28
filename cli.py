"""
Fintel CLI - Financial Intelligence Command Line Interface.

Usage:
    fintel news [--category CATEGORY] [--limit N]
    fintel macro
    fintel live [--port PORT]

Examples:
    fintel news --category market          # Market-wide news only
    fintel macro                           # FRED indicators and headwinds
    fintel live                            # Local sidecar on 127.0.0.1
"""

import argparse
import sys
import logging

from config import validate_config


def setup_logging(verbose: bool) -> None:
    """Configure logging based on verbosity."""
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def cmd_news(args: argparse.Namespace) -> int:
    """Show news."""
    setup_logging(args.verbose)

    from orchestration.news_aggregator import NewsAggregator
    from domain import NewsCategory

    print("Fetching news...", file=sys.stderr)
    aggregator = NewsAggregator()

    if args.category == "market":
        news = aggregator.get_market_news(limit=args.limit)
    elif args.category == "social":
        news = aggregator.get_social_sentiment(limit=args.limit)
    elif args.category == "company":
        news = [n for n in aggregator.aggregate()[:args.limit * 2]
                if n.category in [NewsCategory.COMPANY, NewsCategory.SECTOR]][:args.limit]
    else:
        news = aggregator.aggregate()[:args.limit]

    if not news:
        print("No news found.", file=sys.stderr)
        return 0

    print(f"\n{'='*60}")
    print(f"  NEWS ({args.category.upper()})")
    print(f"{'='*60}")

    priority_icons = {
        "critical": "🚨",
        "high": "⚠️ ",
        "medium": "📌",
        "low": "📎",
    }

    for item in news:
        icon = priority_icons.get(item.priority.value, "  ")
        score = int(item.relevance_score * 100)

        print(f"\n{icon} {item.title}")
        print(f"   {item.source} | {item.category.value} | Relevance: {score}%")

        if item.tickers_mentioned:
            print(f"   Tickers: {', '.join(item.tickers_mentioned[:5])}")
        if item.url:
            print(f"   {item.url}")

    print()
    return 0


def cmd_macro(args: argparse.Namespace) -> int:
    """Show macro environment."""
    setup_logging(args.verbose)

    from adapters import FredAdapter
    from domain import identify_headwinds, MacroIndicator, Trend, Impact

    print("Fetching macro data...", file=sys.stderr)
    fred = FredAdapter()

    try:
        observations = fred.get_all_indicators()
    except Exception as e:
        print(f"Error fetching macro data: {e}", file=sys.stderr)
        return 1

    print(f"\n{'='*60}")
    print("  MACROECONOMIC ENVIRONMENT")
    print(f"{'='*60}")

    print("\n### Key Indicators\n")
    print(f"{'Indicator':<30} {'Value':>12} {'Unit':<10}")
    print("-" * 55)

    indicators = []
    for obs in observations:
        name = obs.data.get("name", "Unknown")
        value = obs.data.get("value", 0)
        unit = obs.data.get("unit", "")

        print(f"{name:<30} {value:>12.2f} {unit:<10}")

        indicators.append(MacroIndicator(
            name=name,
            series_id=obs.data.get("series_id"),
            current_value=value,
            unit=unit,
            trend=Trend.STABLE,
            impact_assessment=Impact.NEUTRAL,
        ))

    # Identify risks
    risks = identify_headwinds(indicators)

    if risks:
        print("\n### Headwinds & Risks\n")
        for i, risk in enumerate(risks[:5], 1):
            severity_pct = int(risk.severity * 100)
            print(f"{i}. {risk.name} (severity: {severity_pct}%)")
            print(f"   {risk.description}")
            print()

    return 0


def cmd_live(args: argparse.Namespace) -> int:
    """Run the live sidecar (imported lazily: pulls in yfinance)."""
    setup_logging(args.verbose)
    from presentation.live_server import serve

    return serve(args.port)


def main(argv: list[str] | None = None) -> int:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="fintel",
        description="Financial Intelligence System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  fintel news --category market      Market-wide news
  fintel macro                       Macro indicators
  fintel live                        Local live data sidecar
        """,
    )

    # Global flags
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable verbose/debug output",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # News command
    news_parser = subparsers.add_parser("news", help="Show news")
    news_parser.add_argument(
        "-c", "--category",
        choices=["all", "market", "company", "social"],
        default="all",
        help="News category",
    )
    news_parser.add_argument("-n", "--limit", type=int, default=10, help="Number of items")
    news_parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    news_parser.set_defaults(func=cmd_news)

    # Macro command
    macro_parser = subparsers.add_parser("macro", help="Show macro environment")
    macro_parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    macro_parser.set_defaults(func=cmd_macro)

    # Live sidecar command
    live_parser = subparsers.add_parser(
        "live", help="Run the live local data sidecar (127.0.0.1 only)"
    )
    live_parser.add_argument(
        "--port", type=int, default=None, help="Port (default: $FINTEL_LIVE_PORT or 8765)"
    )
    live_parser.set_defaults(func=cmd_live)

    args = parser.parse_args(argv)

    # Validate configuration after parsing args (avoids warnings on --help)
    is_valid, messages = validate_config()
    if not is_valid:
        print("Configuration validation failed:", file=sys.stderr)
        for msg in messages:
            if msg.startswith("ERROR"):
                print(f"  ✗ {msg}", file=sys.stderr)
        return 1

    # Show warnings if any
    warnings = [m for m in messages if not m.startswith("ERROR")]
    if warnings and args.verbose:
        for msg in warnings:
            print(f"Warning: {msg}", file=sys.stderr)

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
