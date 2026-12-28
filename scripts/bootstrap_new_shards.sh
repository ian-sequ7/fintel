#!/usr/bin/env bash
# Owner-run: build SEC shards only for universe tickers that have no shard yet.
# Run from the repo root in your own terminal. Progress is unbuffered in the log.
# .env (FINTEL_SEC_CONTACT) is loaded by the scripts' own load_dotenv; no env values are printed.
set -euo pipefail
cd "$(dirname "$0")/.."
LOG="${1:-bootstrap_new_shards.log}"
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
todo = [t["ticker"] for t in u["tickers"] if sec_shards.read_shard(t["ticker"]) is None]
print(f"{len(todo)} of {u['count']} tickers need shards", flush=True)
res = sec_shards.build_shards(todo, time_budget_s=10**6)
print(f"{res['written']} written, {res['unchanged']} unchanged, {len(res['errors'])} errors", flush=True)
for e in res["errors"][:30]:
    print(" -", e, flush=True)
PY
