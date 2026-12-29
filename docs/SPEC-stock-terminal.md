# SPEC: Stock page as a personal terminal

Status: DRAFT 2026-12-26. Owner decisions are quoted from 2026-12-26. Items marked VERIFIED were checked live today. Items marked UNVERIFIED still need a check.

## Intent crystal
- **Surface request:** "replicate yahoo finance ... hedge fund esc details immediately available ... almost like a custom bloomberg terminal open source".
- **Underlying need:** one page per ticker that answers "what is it doing, who owns it, does it pass my rules" without leaving the page.
- **Success:**
  - All 516 tickers get the full page.
  - Smart money is visible above the fold.
  - Every number shows its source and as-of date.
  - The public repo commits only SEC-derived data.
- **Constraints:**
  - Runs on localhost only (Astro, `output:'server'`, node adapter).
  - Data policy is "Live local fetch". Yahoo, Finnhub and Tiingo data is never committed.
  - IPS rule 12: smart money, insider and Congress data is context only and never changes a verdict or rank.
  - D4, D5 and G7 stay private.

## Decisions
| # | Decision | Recommendation | Reversibility |
|---|---|---|---|
| D1 | Live layer runtime | **Python sidecar** (`fintel live`, stdlib ThreadingHTTPServer on 127.0.0.1). Astro API routes proxy to it. First pass was Node with yahoo-finance2 4.1.0 (VERIFIED on npm). It was rejected for three reasons: it duplicates the Yahoo logic, the policy run is Python/yfinance anyway, and yfinance `earnings_dates` gives more than 4 EPS surprises while Yahoo's quoteSummary `earningsHistory` gives 4. | moderate |
| D2 | Policy screen | **CI commits SEC gate facts only.** These are G1, G2, G3 and G5 plus SEC rank inputs, with `verdict:null`. A **local run** computes the full verdict and rank and writes to the gitignored `data/local/`. The alternative was to commit verdicts and ranks with Yahoo values stripped. It is legally low-risk but still requires Yahoo and Tiingo fetches inside public CI, and Tiingo's free plan is "internal use only". | easy: you can switch to the alternative later |
| D3 | Page rendering | Make `[ticker].astro` `prerender=false`, so it renders on each request. Remove `getStaticPaths` and DETAIL_CAP. | easy |
| D4 | Committed SEC layout | One shard per ticker at `frontend/public/data/sec/{T}.json`. Only tickers with new filings change, so git churn stays low. | easy |
| D5 | Local overlay | `report.ts` loads the committed `report.json`, then deep-merges `data/local/report.local.json` (read with fs on each request, not imported) when it exists. Existing pages keep working after a local run. | easy |
| D6 | History rewrite | **Recommend** one `git filter-repo` pass after Phase C to purge `stockDetails.json`, `allStocks.json`, `smartMoney.json`, and old `report.json` versions that contain allStocks, picks or briefing. The pack is 157.5 MB (VERIFIED). Cost: SHAs change and forks/clones keep their copies. It is not urgent. Do not do it without the owner. | hard |

## Page layout and data-source map
"CI" means committed SEC-derived data. "Live" means fetched through the sidecar and cached in `data/cache/live/`, which is gitignored because `data/cache/` already is.

| Section (top to bottom) | Source | Where | Cache TTL | Failure UI |
|---|---|---|---|---|
| Quote header (price, change, day range, cap, volume, next earnings) | yfinance `fast_info` / `calendar` | Live, polled every 15s in market hours | 15s quote, 6h calendar | Last cached value with a grey "as of hh:mm" stamp. Shows a dash if there is no cache. |
| Chart: 1D (5m), 5D (15m), 1M (1h), 6M/1Y (1d), 5Y (1wk), 10Y (1mo). SMA50/200, BB, RSI and MACD toggles | yfinance `history` with 200 extra bars of lookback. Indicators computed client-side in `data/indicators.ts`. | Live | 60s intraday, 6h daily+ | "Chart unavailable" plus a retry button |
| **Smart money (above the fold)**: curated 9 funds (shares, value, % of fund, Q/Q, quarter label, stale badge) plus NANC weight | existing `smartMoneyV2` (13F via EDGAR plus N-PORT) | CI `report.json` | daily | "No curated fund holds TICKER (period)" |
| Insiders, last 90 days (name, title, code, shares, $, date, 10b5-1) | SEC Form 4 XML | CI shard `insiders` | daily | "No Form 4 filings in 90d" or "SEC fetch failed (as of)" |
| Top institutional holders (20) | SEC Form 13F data set | CI shard `holders13f` | quarterly | "Data set not yet processed for (period)" |
| Key stats (P/E, fwd P/E, PEG, beta, 52w, div yield, shares out) | yfinance `info`. Shares outstanding come from SEC dei. | Live, with an SEC fallback for shares | 1h | Per-field dash |
| My rules: verdict, per-gate value/source/as-of, rank breakdown | Local run (full). CI shard `gates` (SEC-only). | Local overlay, else CI | local run, daily | Show the SEC gates plus "Verdict needs local run: `scripts/policy_screen.py --all --local`" |
| Financials tab: IS, BS, CF, annual and quarterly, about 10 years | SEC companyfacts | CI shard `financials` | when a filing changes | "No XBRL facts" and the tags tried |
| Analysis: estimates, last 8 EPS surprises, recommendation trends | yfinance `earnings_estimate`, `earnings_dates`, `recommendations` | Live | 6h | Shows the count it got ("4 of 8") |
| News | Finnhub `/company-news`, with yfinance `news` as fallback | Live | 15m | "No news" |
| Profile | yfinance `info` (summary, employees, site). CIK and SIC from SEC. | Live plus CI | 24h | SEC name and SIC only |
| My fit (optional, local only) | `scripts/personal_checks.py --json` writes to `data/private/fit/{T}.json`, which is gitignored | Local file | n/a | Panel hidden when the file is missing |

## Modules (no code)
**Python, CI side (SEC only)**
- `adapters/sec_form4.py` (new). Lists issuer Form 4 filings from `data.sec.gov/submissions/CIK##########.json`. VERIFIED: the AAPL issuer submissions list 592 Form 4 filings, with primaryDocument `xslF345X06/form4.xml`. It fetches the raw XML at the accession folder, using the filename without the xsl prefix (UNVERIFIED path rule) and parses the non-derivative transactions. Its output rows use the keys `domain/insider_context.insider_summary` already reads (`transaction_date`, `transaction_code`, `shares_change`, `transaction_price`) plus `name`, `title`, `accession` and `is10b5_1`. The XML element name for the 10b5-1 flag is UNVERIFIED.
- `adapters/sec_13f_dataset.py` (new). It finds the newest zip by scraping the SEC data-sets page, not by building the URL. VERIFIED: the path prefix changed from `structureddata` to `datastandardsinnovation`. The newest is `01sep2026-30nov2026_form13f.zip`, 109 MB, last-modified 2026-12-14. It streams `SUBMISSION.tsv`, `COVERPAGE.tsv` and `INFOTABLE.tsv`.
  - Format (VERIFIED in the readme and the zip directory): tab-delimited UTF-8. The join key is ACCESSION_NUMBER.
  - Columns (VERIFIED): SUBMISSION has `PERIODOFREPORT` and `CIK`. COVERPAGE has `ISAMENDMENT`, `AMENDMENTTYPE` and `FILINGMANAGER_NAME`. INFOTABLE has `CUSIP`, `FIGI`, `VALUE` (whole dollars since 2023-01-03), `SSHPRNAMT`, `SSHPRNAMTTYPE` and `PUTCALL`.
  - Processing: filter to the universe CUSIPs and the latest PERIODOFREPORT. Reuse `sec_13f_v2.apply_amendments` and `aggregate`.
- `orchestration/sec_shards.py` (new). Makes one submissions call per ticker per run. That call drives both jobs:
  - It refetches companyfacts only when the newest 10-K or 10-Q accession differs from the shard's `sourceFiling`.
  - It parses only Form 4 accessions the shard does not already have. The committed shard works as the cache.
- `orchestration/insider_context.py`: the default fetcher changes from `_finnhub_fetch` to the SEC adapter. The injection point already exists.
- `adapters/sec_facts.py`: add `statements(facts) -> {annual, quarterly}` alongside `get_annual_metrics`.
- `orchestration/policy_screen.py` (after PR #6 it has `_gather_inputs`, `_screen_inputs` and `_tiingo_check`): add a `sec_only` mode. It builds ScreenInputs from SEC alone and emits checks with `verdict:null`.
- `scripts/generate_frontend_data.py`: add `--public`, the CI mode. It writes `report.json` (generatedAt, smartMoneyV2, policyScreen SEC-only, macro, news) and the shards. Add `--local` too. It writes `data/local/report.local.json` (allStocks, picks, full policyScreen, briefing, backtest, smartMoney v1 options).

**Python, local side**
- `presentation/live_server.py` (new), started with `python -m fintel live`. It binds to 127.0.0.1:8765, uses a per-ticker lock (yfinance thread-safety is UNVERIFIED) and stores its TTL cache in the existing `adapters/cache.py` PersistentCache. Endpoints:
  - `GET /quote/{T}`
  - `/chart/{T}?range=`
  - `/stats/{T}`
  - `/analysis/{T}`
  - `/news/{T}`
  - `/profile/{T}`
  - `/heatmap`, a batch download for all 516 tickers with a 5-minute TTL.
- `scripts/dev.sh` (new). It starts the sidecar and Astro together.

**Frontend**
- `src/pages/api/live/[ticker]/[section].ts` and `src/pages/api/live/heatmap.ts` proxy to the sidecar. When the sidecar is down they return 503 `{error, sidecar:"down"}`.
- `src/data/sec.ts` reads shards with fs. `src/data/report.ts` adds the overlay merge (D5).
- New components:
  - `QuoteHeader.tsx` (polling island)
  - `ChartPanel.tsx`, which replaces PriceChart and fixes the IndicatorChart TS errors (VERIFIED: TS2345 at L313 and TS2677 at L323). Keep the lightweight-charts attribution visible. Bump from ^5.1 to 5.4.0.
  - `SmartMoneyPanel.astro`, which replaces SmartMoneyLine
  - `InsiderTable.astro`
  - `HoldersTable.astro`
  - `KeyStats.tsx`
  - `FinancialsTabs.astro`
  - `AnalysisPanel.tsx`
  - `NewsPanel.tsx`
  - `ProfileCard.tsx`
  - `MyFitPanel.astro` (local only)
- `PolicyPanel.astro` is extended with rank metrics. Delete `TradingViewWidget.tsx`.

### Shard contract `frontend/public/data/sec/{T}.json` (schema 1)
- **Top level:** `ticker`, `cik`, `generatedAt`, `sourceFiling{accession, form, filed}`, `sharesOutstanding{value, asOf}`.
- **`financials`:** has `annual` and `quarterly`, each `{periods[], lines{revenue, grossProfit, operatingIncome, netIncome, epsDiluted, cash, totalAssets, totalLiabilities, equity, debt, ocf, capex, fcf, sbc, ...: number|null[]}, tags{line: tagUsed}}`.
- **`insiders`:** `{windowDays:90, asOf, rows[], summary{buys, sells, buyValue, sellValue}}`.
- **`holders13f`:** `{period, datasetFile, rows[{cik, name, shares, value, pctOfShares|null, changeShares|null, changeType}], filers}`. Q/Q is computed against the previous committed shard. `pctOfShares` is null for multi-class tickers.
- **`gates`:** `[{code, result, value, source, asOf}]`, SEC codes only.

Size estimate: about 30 KB per shard, about 15 MB in total (UNVERIFIED).

## Migration (Phase C): stop committing Yahoo data
- **Workflow (`refresh-data.yml`):**
  - Run `--public`.
  - Stage only `frontend/src/data/report.json` and `frontend/public/data/sec/`.
  - Remove the TIINGO and FINNHUB secrets.
  - Run once a day (11:00 UTC). A step to process the 13F data set runs only when a new zip appears.
  - Add a manual `bootstrap` input for the first full fetch: about 8k SEC requests, about 20 minutes (UNVERIFIED).
- **Repo:** `git rm --cached` stockDetails.json, allStocks.json and smartMoney.json. Add them to `.gitignore` along with `data/local/`.
- **What breaks, and the fix for each:**
  - **heatmap.astro:** becomes an island fed by `/api/live/heatmap`.
  - **index.astro, picks/*, briefing:** read from the overlay and show an empty state with the run command when it is missing.
  - **policy.astro:** shows SEC gates when the overlay is missing.
  - **smartmoney.astro:** v1 options signals become local only. Plan to move the page to v2.
  - **api/health.ts:** `stockCount` reads `report.allStocks` and must count shards instead. Keep PR #6's 100h age limit.
  - **scripts/health_check.py:** the Yahoo check becomes "local only".
  - **scripts/policy_screen.py, macro_alarm.py, personal_checks.py:** they read `report.json` and must read the overlay where they need Yahoo fields.
  - **Tests:** `test_detail_selection` (cap removed, delete detail_selection), `test_insider_context` (SEC fetcher fixtures), `test_policy_screen` (sec_only mode), `test_generated_at_timezone`.
- **New guard test, `tests/test_redistribution.py`:** it asserts that no committed JSON contains the keys `priceHistory`, `currentPrice` or `marketCap`, or a source string containing "Yahoo", "Finnhub" or "Tiingo". It also extends `test_privacy` to `data/local` and `data/private`.
- **Out of scope, flagged:** FRED macro (some series are third-party licensed) and RSS headlines in `report.json`. See Q3.

## Phases
**A. Layout with existing data**
- New section order, with SmartMoneyPanel above the fold.
- ChartPanel with IndicatorChart fixed. TradingViewWidget removed.
- PolicyPanel shows the rank breakdown.
- Done when:
  - `tsc` is clean.
  - The 60 detailed tickers render every section, with empty states elsewhere.
  - Playwright screenshots of PANW, LLY and a non-detail ticker are in place.

**B. SEC data**
- `sec_form4`, `sec_13f_dataset`, `sec_shards` and the statements extractor.
- Insider context moves to SEC.
- Financials, Insider and Holders tables on the page.
- Done when:
  - Shards exist for all 516 tickers.
  - AAPL's holders top 20 includes Vanguard and BlackRock entities.
  - Form 4 rows for 3 tickers match EDGAR by hand.
  - Financials revenue matches the 10-K for 3 tickers.
  - The isolation test proves verdicts are unchanged.

**C. Live local plus the migration**
- Sidecar, proxy routes, live islands, D5 overlay, `--public` and `--local` modes, the workflow change, and the redistribution guard.
- Done when:
  - A CI run commits SEC files only and the guard test passes.
  - All 516 tickers render live on localhost.
  - With the sidecar off, SEC sections render and live sections show their failure UI.
  - The local run fills in verdicts.
  - The history-rewrite recommendation goes to the owner.

## Risks and assumptions
- Yahoo scraping can break or rate-limit. Mitigations: per-section failure UI, the TTL cache, and Finnhub as a fallback for quote and news. The terminal must never hard-fail.
- 13F double counting: parent filers and sub-advisers can report the same shares. Show holders as filed and never sum them into "% institutional".
- 13F lag: the data set comes out about 2 weeks after its window (VERIFIED: Dec 14 for a window ending Nov 30). Late amendments land in the next window. Curated funds use EDGAR directly, so they are fresher. Label both.
- CUSIP-to-ticker mapping: the `data/cusip_tickers.json` cache has 280 entries, 233 of them mapped (VERIFIED). Universe CUSIPs need mapping first. Use INFOTABLE's `FIGI` column when it is present. Resolving the top CUSIPs by value through OpenFIGI could take more than an hour the first time (UNVERIFIED).
- Form 4 raw XML path and 10b5-1 element: UNVERIFIED.
- yfinance thread-safety and `earnings_dates` depth (whether it really gives 8 or more): UNVERIFIED. Do a spike in Phase C.
- The `[ticker].astro` imports `stockDetails.json` statically. After D3 that file must not be imported (it will be gitignored).
- Committed shards with daily churn could grow the repo. The mitigations are the per-ticker files and the accession short-circuit.
- Assumption: the owner runs `--local` daily (manually or with launchd) for verdicts, picks and the heatmap baseline.

## Open questions for the owner
1. D2: are you OK with the public repo showing SEC gate facts but no PASS/FAIL verdicts, or do you prefer committing verdicts and ranks with Yahoo values stripped?
2. Should the history rewrite (D6) run after Phase C?
3. FRED macro and RSS headlines are still committed. Should they move local too?
4. Should picks, backtest and briefing (Yahoo-based) become local only or be retired?
5. Do you want the My fit panel, or should D4, D5 and G7 stay CLI-only?
6. Should the local run be automated with a launchd schedule?

## Owner decisions (2026-12-26)
- Q1 / D2: **GitHub keeps computing the policy screen**, committing only verdict, rank and SEC-derived values. Yahoo-derived values (PEG, drawdown, estimates) are shown live from the local sidecar. No local job is needed for verdicts. (This overrides the spec's local-run default.)
- Q2: **History rewrite after Phase C.** One `git filter-repo` pass. The owner runs the force-push commands.
- Q3: **News headlines move local** (live fetch). FRED macro stays committed (public-domain series only; verify each series' copyright).
- Q4: **Retire picks, backtest and briefing** (delete, don't port). Done in Phase C.
- Q5: **Build the local "My fit" panel** (D4/D5/G7 from FINTEL_PRIVATE_PORTFOLIO). Local only, never committed or prerendered into anything tracked. Phase C, once pages render per request.
- Q6: Not needed (follows from Q1).
- Design bar (owner): "make sure this embodies the effectiveness and understanding that bloomberg terminal and other high end software give." Aim for dense, scannable, every number labeled with source and as-of, comparisons in context, and keyboard-first navigation.

## Migration done (2026-12-27)
**Committed (public):**
- `frontend/src/data/report.json`: sanitized policy screen (D1/D2/D3/G4/G6 values are null, no sector/marketCap/rankScore, no Yahoo rank metrics), FRED macro with the rule C market value null, smart money v2.
- `frontend/public/data/sec/*.json` SEC shards, `config/universe.json` and `frontend/src/data/universe.json` (sector buckets from Wikipedia GICS).
- `tests/test_redistribution.py` guards all of the above (empty allowlist).

**Live only (local sidecar, `npm run terminal`):** quotes, charts, stats, analysis, profile, per-ticker news, gate values (`/gates/{T}`), market headlines (`/marketnews`), heatmap, watchlist. Caches live in gitignored `data/local/`.

**Retired:** picks, backtest, briefing pages and scripts, calendar adapter, detail_selection, `stockDetails/allStocks/smartMoney` JSON.

**Still TODO:**
- ~~Old engines PR~~ done: scoring, backtest, strategies, Pipeline, json_api/report/export, sec_13f v1 removed. Left: db/ and picks-era adapters (congress, finviz, reddit, finnhub, capitol_trades) kept pending owner call.
- History rewrite (`git filter-repo`, D6), owner decision, not done.
- Workflow still passes FINNHUB/TIINGO secrets and runs twice daily; the spec's daily schedule, bootstrap input and 13F step are not applied.
- HeatMap.tsx still carries its own live overlay fetch (HeatMapLive supersedes it).
- React hydration error #418 appears in the console on stock pages (not investigated).
- `astro check` not installed, so `.astro` files are checked by build only.
