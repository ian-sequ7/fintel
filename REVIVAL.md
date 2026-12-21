# Fintel revival: Phase 0 status (2026-12-21)

Branch `revival-2027`, fast-forwarded from `origin/main`. The 453 CI data-refresh commits since Feb 4, 2026 touch only `frontend/src/data/report.json`.

| Component | Status | Cause | Fix / next step |
|---|---|---|---|
| Install via `uv sync` | ❌ broken | `pyproject.toml` uses hatchling, but the code lives at the repo root (no `fintel/` package dir), so the editable build fails | Install as CI does: `uv pip install -r requirements.txt` + `PYTHONPATH=.`. Later: either add `[tool.hatch.build.targets.wheel] packages=["."]`-style config or drop the build-system. Kept as is for now |
| `numpy==2.4.0` pin | ⚠️ | Yanked upstream ("backward compatibility bug") | Bump the pin to the next 2.4.x patch when touching requirements |
| Test suite | ✅ 216/216 | One failure fixed: `get_scoring_stats()` returned `{"total": 0}` with no scores, so `pipeline.py:1226` raised `KeyError: 'passing_filters'` when every adapter failed | `domain/scoring_bridge.py`: the empty case now returns the same keys |
| Yahoo (yfinance 1.0) | ✅ | — | — |
| Cache / SQLite DB | ✅ | 8,287 entries, writable | — |
| FRED | ❌ live, ✅ cached | The keyless CSV endpoint (`fredgraph.csv`) returns HTML error pages for most series under rapid sequential requests (21 of 35 in one sweep). `TEDRATE` was discontinued in Jan 2022. `WILL5000PR`, `GOLDAMGBD228NLBM` and `BOGZ1…` may also be discontinued (unverified; the HTML responses masked it) | **Blocks Phase 1.** (1) Use the official FRED API with a free key (`FINTEL_FRED_KEY` in `.env`; done in Phase 1), (2) throttle and back off, (3) prune or replace dead series. The rule C series still respond: DGS10, T10Y3M, BAMLH0A0HYM2, VIXCLS (SAHMREALTIME was throttled) |
| Finnhub | ⚠️ skipped | No API key configured (optional) | Leave optional |
| SEC 13F | ⚠️ partial | Several fund CIKs return 404 or have no recent 13F (e.g. Matrix, Canyon, Moore, Jana) | Prune the fund list, or refresh CIKs from EDGAR |
| Finviz, Capitol Trades scraper, Reddit, RSS | ❓ not smoke-tested | Phase 0 ran tests and the health check only, not a live full pipeline | Smoke-test each before Phase 2 |
| CI `refresh-data.yml` | ✅ running | Pushes market data twice each weekday | — |
| Privacy | ✅ | No personal portfolio data added | The Phase 1+ private-file pattern and denylist check are still to be built |

## How to run locally (as CI does)
```bash
uv pip install --python .venv/bin/python -r requirements.txt pytest-asyncio
PYTHONPATH=. .venv/bin/python -m pytest -q
PYTHONPATH=. .venv/bin/python scripts/health_check.py
```

# Phase 1: macro alarm (rule C), 2026-12-21

- `adapters/fred.py`: uses the official FRED JSON API when `FINTEL_FRED_KEY` is set. Otherwise it falls back to the keyless CSV endpoint with pacing and backoff, and treats HTML error pages as failures. Adds `get_history()`. Removed the discontinued `TEDRATE`. The key is never logged; error messages omit URLs.
- `domain/macro_rules.py` (pure) + `config/macro_rules.toml` (thresholds): curve re-steepening after inversion, HY OAS > 6, Sahm >= 0.5; REVIEW if >= 2 fire or VTI is > 20% below its 52-week high. Info-only warnings: HY OAS > 5, 10y > 5.5. Optional `min_inversion_depth`.
- `orchestration/macro_alarm.py`: fetches live inputs and never raises. `scripts/macro_alarm.py` prints the status; `--write` patches the local report.json.
- The pipeline writes `macro.ruleC` into report.json. `MacroAlarmPanel.astro` sits at the top of /macro.
- Tests: `tests/test_macro_rules.py` (13, synthetic fixtures). Full suite 229/229.
- CI: `refresh-data.yml` passes `FINTEL_FRED_KEY` from repo secrets. **Add the secret on GitHub**, or the hosted alarm may show INCOMPLETE (the keyless endpoint returned 403 for T10Y3M/BAMLH0A0HYM2).

Live result 2026-12-21: **WATCH**. The curve signal is ON only because of a shallow Jun-Aug 2025 dip (-0.02 to -0.04). The main inversion (Nov 2022-Nov 2024, as low as -1.73) ended 25 months ago. HY 3.65, Sahm -0.03, VTI -5.7% from its 52-week high: all off.
