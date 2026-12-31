"""
Quoted facts from a ticker's latest 10-Q/10-K (context only; never affects the screen).

    .venv/bin/python scripts/filing_reader.py MSFT --dry-run   # fetch + section, no API call
    .venv/bin/python scripts/filing_reader.py MSFT             # calls the Claude API

See docs/filing-reader.md. Outputs stay under data/local/filing_reader/ (gitignored).
"""

import argparse
import logging
import math
import os
import re
import sys
from dataclasses import asdict
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from adapters.sec_facts import SecError  # noqa: E402
from filing_reader import reader, sections, sec  # noqa: E402

OUTPUT_DIR = project_root / "data" / "local" / "filing_reader"
KEY_ENV_VARS = ("FINTEL_ANTHROPIC_KEY", "ANTHROPIC_API_KEY")
_TICKER = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")


def _positive_usd(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError(f"must be a positive finite number: {text!r}")
    return value


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Quoted facts from the latest 10-Q/10-K.")
    p.add_argument("ticker", type=str.upper)
    p.add_argument("--dry-run", action="store_true", help="fetch and section only; no API call, no key")
    p.add_argument("--form", choices=sec.FORMS, help="read the latest of this form (default: newest of either)")
    p.add_argument("--model", default=os.environ.get("FINTEL_FILING_MODEL") or reader.DEFAULT_MODEL,
                   help="default: $FINTEL_FILING_MODEL or %(default)s")
    p.add_argument("--max-cost", type=_positive_usd, default=reader.DEFAULT_MAX_COST,
                   help="refuse the call if its worst-case USD cost exceeds this (default: %(default)s)")
    p.add_argument("--max-input-tokens", type=int, default=reader.DEFAULT_MAX_INPUT_TOKENS,
                   help="excerpt budget (default: %(default)s)")
    p.add_argument("--key-env", help=f"env var holding the API key (default: {' then '.join(KEY_ENV_VARS)})")
    p.add_argument("--force", action="store_true", help="call the API even if this filing was already read")
    args = p.parse_args(argv)
    if not _TICKER.fullmatch(args.ticker):
        p.error(f"not a ticker: {args.ticker!r}")
    return args


def _make_client(key_env: str | None):
    names = (key_env,) if key_env else KEY_ENV_VARS
    key = next((os.environ[n] for n in names if os.environ.get(n)), None)
    if not key:
        raise ValueError(f"no API key: set {' or '.join(names)}")
    import anthropic

    # No automatic retries: a retried request can be billed again, past --max-cost.
    return anthropic.Anthropic(api_key=key, max_retries=0)


def _run(args: argparse.Namespace) -> int:
    reader.price_for(args.model, 0)  # unknown model: fail before any request
    filing, prior, amended = sec.latest_and_prior(args.ticker, args.form)
    for a in amended:
        print(f"WARNING: newer {a.form} filed {a.filed} is not read: {a.url}")
    out_dir = OUTPUT_DIR / args.ticker
    saved = out_dir / f"{filing.accession}.json"
    if saved.exists() and not args.force and not args.dry_run:
        print(f"Already read {filing.form} {filing.accession}: {saved.with_suffix('.md')} (--force to re-run)")
        return 0

    cache_dir = OUTPUT_DIR / "cache"
    texts = {"current": sections.html_to_text(sec.fetch_document(filing, cache_dir))}
    if prior:
        texts["prior"] = sections.html_to_text(sec.fetch_document(prior, cache_dir))
    blocks = sections.build_blocks(texts["current"], filing.form, texts.get("prior"), prior and prior.form)
    if not blocks:
        raise ValueError(f"no readable sections found in {filing.url}")
    blocks = sections.fit_budget(blocks, args.max_input_tokens)

    print(f"{args.ticker} {filing.form} filed {filing.filed}: {filing.url}")
    if prior:
        print(f"Prior for risk factors: {prior.form} filed {prior.filed}")
    for b in blocks:
        note = "  TRUNCATED" if b.truncated else ""
        print(f"  {b.id:28s} {len(b.text):>8d} chars  ~{sections.estimate_tokens(len(b.text)):>6d} tokens{note}")
    missing = {"mdna", "financial_statements_notes"} - {b.id for b in blocks}
    if missing:
        print(f"WARNING: section(s) not found: {', '.join(sorted(missing))}")

    header = f"Company ticker: {args.ticker}. Form {filing.form} filed {filing.filed}."
    request = reader.build_request(args.model, header, blocks)
    if args.dry_run:
        tokens = reader.estimate_request_tokens(request)
        bound = reader.worst_case_cost(args.model, tokens)
        verdict = "within" if bound <= args.max_cost else "EXCEEDS"
        print(f"Dry run ({args.model}): ~{tokens} input tokens, worst case ${bound:.4f} "
              f"({verdict} --max-cost ${args.max_cost}). No API call made.")
        return 0

    client = _make_client(args.key_env)
    import anthropic

    try:
        items, usage = reader.extract(client, request, args.max_cost)
    except anthropic.APIError as e:
        raise ValueError(f"Claude API call failed: {type(e).__name__}: {e.message}") from None
    verified, dropped = reader.verify(items, blocks, texts)
    result = {
        "ticker": args.ticker,
        "filing": {**asdict(filing), "url": filing.url},
        "prior": {**asdict(prior), "url": prior.url} if prior else None,
        "newer_amendments": [{**asdict(a), "url": a.url} for a in amended],
        "model": args.model,
        "truncated": [b.id for b in blocks if b.truncated],
        "usage": usage,
        "items": verified,
        "dropped": dropped,
    }
    path = reader.write_outputs(out_dir, result)
    print(f"{len(verified)} verified, {len(dropped)} dropped. Summary: {path.with_suffix('.md')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return _run(args)
    except (SecError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(project_root / ".env")
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    reader.log.setLevel(logging.INFO)
    raise SystemExit(main())
