#!/usr/bin/env bash
# Owner-run: re-extract financials for ALL universe tickers after a STATEMENTS_VERSION bump.
# The bump makes every shard refetch companyfacts (~2 SEC calls per ticker: submissions + facts);
# Form 4 accessions already in the shards are reused. Run from the repo root in your own terminal.
# .env (FINTEL_SEC_CONTACT) is loaded by dotenv here; no env values are printed.
set -euo pipefail
cd "$(dirname "$0")/.."
LOG="${1:-rebuild_financials.log}"
export PYTHONUNBUFFERED=1 PYTHONPATH=.
PY="${PYTHON:-.venv/bin/python}"
"$PY" -u - <<'PY' 2>&1 | tee "$LOG"
import logging
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path.home() / "Desktop/projs/fintel/.env")
load_dotenv(Path(".env"))
logging.basicConfig(level=logging.INFO, format="%(message)s")

from orchestration import sec_shards, universe_builder

u = universe_builder.ensure_universe()
if not u:
    raise SystemExit("no universe available")
tickers = [t["ticker"] for t in u["tickers"]]
print(f"rebuilding {len(tickers)} tickers at statements version {sec_shards.STATEMENTS_VERSION}", flush=True)
res = sec_shards.build_shards(tickers, time_budget_s=10**6)
print(f"{res['written']} written, {res['unchanged']} unchanged, {len(res['errors'])} errors", flush=True)
for e in res["errors"][:30]:
    print(" -", e, flush=True)

empty = []
for t in tickers:
    shard = sec_shards.read_shard(t)
    if shard is None or not (shard.get("financials") or {}).get("annual", {}).get("periods"):
        empty.append(t)
print(f"{len(empty)} of {len(tickers)} shards still have empty annual periods:", flush=True)
print(" ".join(empty), flush=True)
PY
