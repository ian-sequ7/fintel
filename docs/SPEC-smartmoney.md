# SPEC: Smart Money rebuild (free data only)

Status: DRAFT 2026-12-21. Owner decisions are quoted. Facts were verified live on 2026-12-21 unless marked otherwise.

## Intent
- **Surface request:** "lets just go free route only ... lets build"
- **Underlying need:** honest, correctly attributed context on what proven long-term investors (and Congress, via a free proxy) hold. Shown next to the Policy Screen, never as a buy signal.
- **Success:**
  - Every displayed holding has the right fund, the right ticker, a quarter label and a change type.
  - Nothing is shown that can't be verified.
  - Verdicts and ranks are untouched.
- **Constraints:**
  - Free data only. No paid APIs and no API keys required.
  - Public repo, so no personal data.
  - Context only (IPS rule 12).
  - Must fit the CI refresh (60-minute timeout; a run takes ~30 min now).

## Why rebuild (audit 2026-12-21, verified)
- **Fund labels are wrong.** CIK 1336528 is labeled "Bridgewater" but is Pershing Square. 1649339 is labeled "Pershing" but is Scion. 1056831 is labeled "Citadel" but is Fairholme.
- **The CUSIP map is a hand-made 32-entry list, and wrong.** OpenFIGI confirms 17275R102 is CSCO (mapped to C) and 126650100 is CVS (mapped to CVX). 54 of 100 rows have a blank ticker.
- **Every row reads "new position".** CI has no prior quarter stored, so there is nothing to compare against.
- **No putCall parsing,** so options are counted as stock.
- **Congress shows 0 rows.** All three sources fail: the Playwright scraper, S3 returns 403, and Finnhub returns 403 because it is premium.

## Decisions
1. **Funds** (owner: "i agree im down with this"). These are long-term, concentrated, low-turnover managers. Quant and macro giants are excluded.

   All CIKs were verified via SEC submissions on 2026-12-21. Two are stale (see 3).

   | CIK | Fund | Latest 13F (period) |
   |---|---|---|
   | 1067983 | Berkshire Hathaway | 2026-09-30 |
   | 1336528 | Pershing Square | 2026-03-31 (**stale**) |
   | 1061768 | Baupost Group | 2026-09-30 |
   | 1112520 | Akre Capital | 2026-09-30 |
   | 1096343 | Markel Group | 2026-09-30 |
   | 860643 | Gardner Russo & Quinn | 2026-09-30 |
   | 1759760 | H&H International (Duan Yongping) | 2026-09-30 |
   | 1709323 | Himalaya Capital (Li Lu) | 2026-09-30 |
   | 1649339 | Scion (Burry) | 2025-09-30 (**stale**) |

2. **CUSIP to ticker.** Use OpenFIGI `/v3/mapping` without a key. Verified: 25 requests per 60 seconds, multiple jobs per request, prefer `exchCode=US`. Fallback is an exact normalized-name match of `nameOfIssuer` against SEC `company_tickers.json`. If neither resolves the CUSIP, the row stays unmapped, and is **hidden** rather than guessed. Cache the CUSIP-to-ticker map on disk and commit it (public data, so it can be committed), so repeat runs make almost no OpenFIGI calls.
3. **Changes.** Diff each fund's latest two 13F-HR filings (amendments explained below):
   - **NEW:** in the current quarter, not the prior one.
   - **ADDED:** shares up by more than 5%.
   - **TRIMMED:** shares down by more than 5%.
   - **SOLD OUT:** in the prior quarter, not the current one.
   - **UNCHANGED:** everything else.

   Each fund carries `period_of_report` and `filed`. A fund whose latest period is more than 1 quarter behind the newest period across all funds is marked **stale**. It is shown with a stale badge and excluded from per-stock counts.
4. **Parsing rules.**
   - Exclude rows with `putCall` (options).
   - Use shares (`sshPrnamt`, type SH). Skip PRN.
   - Value units: since the 2023 rule change filers report dollars, not thousands. Normalize by the report date, and sanity-check against shares × price.
   - Amendments (13F-HR/A, `amendmentType` RESTATEMENT vs NEW HOLDINGS): a restatement replaces the original; "new holdings" are added to it.
5. **Congress (free proxy).** Show **NANC holdings** from SEC **N-PORT-P**. NANC's CIK is 1742912 (Tidal Trust I), filtered to seriesId S000088363. The latest is for 2026-09-30, filed 2026-11-25, so data lags about 2 months.
   - Label it: "NANC copies disclosed trades of Democratic members of Congress; holdings as of <date>. Context only. Evidence that copying Congress beats the market is weak."
   - **KRUZ (Republican copycat) is UNVERIFIED.** It is absent from SEC `company_tickers_mf.json`, so it may be closed. Include it only if found.
6. **Where it shows.**
   - `/smartmoney` is re-enabled for **verified** sections only:
     - a per-fund table: top holdings, then changes;
     - a "most held by tracked funds" table;
     - the NANC panel.

     Each verified section gets its own flag. The old unverified sections stay hidden.
   - **Stock pages** get one line: "Held by N tracked funds (latest quarter): +a added, −t trimmed, new: …; NANC weight x%".
   - Nothing feeds `verdict`, `reason` or `rank`. An isolation test enforces this, as it does for the insider data.
7. **Architecture.**
   - New `adapters/sec_13f_v2.py`: pure parse and diff functions plus SEC fetch, reusing the `sec_facts` contact and pacing.
   - New `adapters/openfigi.py`.
   - New `adapters/sec_nport.py`.
   - New `orchestration/smart_money_v2.py`, which builds `report.smartMoneyV2`. It never raises: on failure it returns an empty section plus an error string.
   - Fund list goes in `config/smart_money.toml`.
   - The old `sec_13f.py` and DB path are retired from the report, but the file stays so its old tests keep passing until it is removed.

## Done criteria
- All 9 funds parse. Each has 2 quarters or is marked stale. 0 rows show a wrong fund label.
- At least 95% of non-option holdings (by value) resolve to a ticker. Unresolved rows are hidden and counted in a coverage line.
- Spot checks match SEC filings by hand:
  - Berkshire: top 5 holdings and one known change.
  - Akre: top 3.
- The NANC panel shows its holdings with the as-of date. KRUZ is shown or explicitly omitted.
- Tests use fixture XML for parsing, amendments, putCall, units, diff types, stale detection and OpenFIGI fallback. Full suite green. Build green.
- CI adds less than 5 minutes on a warm cache.

## Assumptions (flagged)
- A1: OpenFIGI's keyless tier stays free at its current limit. Verified today, but terms can change. Fallback is name-matching.
- A2: The latest 2 filings per fund are enough. No longer history is needed.
- A3: The 5% band for added/trimmed is a judgment call (it ignores noise from rounding and splits). Splits between quarters could look like "ADDED". Mitigation: if share change × price change ≈ 0% value change, treat it as a split.
- A4: Committing the CUSIP cache (public securities data) is fine for a public repo.

## Open questions
- Q1: The 5% threshold for added/trimmed: keep it?
- Q2: Show stale funds (Pershing, Scion) at all, or hide them?
- Q3: Keep the Congress section if KRUZ is gone (only the Democratic side)?

## Decisions on open questions (owner: "lets go" = defaults, 2026-12-21)
- Q1: 5% band for ADDED/TRIMMED: **kept**.
- Q2: Stale funds (Pershing, Scion): **shown with a "stale" badge**, excluded from per-stock counts.
- Q3: Congress section: **kept even if only NANC exists**, labeled one-sided. The label states the disclosure and filing lag means it is curiosity, not an edge.
