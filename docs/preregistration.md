# Pre-registration: Stage 2 rule and cutoff selection (survivorship-free universe)

Written 2027-01-01, before any Stage 2 return has been computed by this analysis. The owner pushes and merges
this before the Stage 2 run; **the merge commit's timestamp is the pre-registration date.**

## What is pinned

Git object hashes (trees for directories, blobs for files). The code is the spec; where this text and the
code differ, report it as a deviation. Replace `<commit>` with the merge commit (or `HEAD`); each command must
print the hash shown.

| path | hash | verify with |
|---|---|---|
| `backtest/` | `29265a48257f5a2041bd8d356d4d21057480a396` | `git rev-parse <commit>:backtest` |
| `universe_history/` | `9c2be9fec429711ccb4f4ca85451d1e81b6e953a` | `git rev-parse <commit>:universe_history` |
| `config/policy.toml` | `9a325f764688d057f0c6573ac36d3994840e9ac0` | `git rev-parse <commit>:config/policy.toml` |
| `config/universe.json` | `e572144c3291e69bce25abb96502ca6e8f4abd01` | `git rev-parse <commit>:config/universe.json` |
| `domain/policy_screen.py` | `68287f66c343d2fad34985adeaece2b7a259c8f9` | `git rev-parse <commit>:domain/policy_screen.py` |
| `adapters/sec_facts.py` | `a845a9b04272ae8c8b86d5c08f447fdf8914a96e` | `git rev-parse <commit>:adapters/sec_facts.py` |
| `scripts/check_stage1_reproduction.py` | `8986ed5c4f59692728dd624bba52f86f34a99612` | `git rev-parse <commit>:scripts/check_stage1_reproduction.py` |
| `docs/stage1_reproduction.sha256` | `1d361a375dd34922fe407de41636ce33a995fad3` | `git rev-parse <commit>:docs/stage1_reproduction.sha256` |

Stage 1 was reproduced with Python 3.12.11, numpy 2.4.6, pandas 2.3.3.

**Data** cannot be committed, so each run writes `input_manifest.json` into its output directory
(`backtest/pins.py`): sha256 of `config/universe.json`, the three Yahoo price files, a manifest of the SEC
companyfacts cache, and from `universe_history`: `universe.json`, `supported_tickers.zip`,
`company_tickers.json`, `cover_hints.json`, and manifests of its price cache and of its submissions (SIC) cache
(one "sha256  file name" line per file, sorted, then hashed). Publish the Stage 2 manifest with the Stage 2 results.
The Stage 2 caches do not exist yet, so their hashes are fixed at run time, not here.

The `backtest/` hash is the tree with the Stage 2 plumbing and the deviations below. The `universe_history/`
hash is corrected: the first version recorded the tree from before pull request #28 (cleaning of mis-scaled
floats, more ticker matches), which was already on main when that version was merged, so it never matched.
The other pins are unchanged.

## Order of work for Stage 2

1. Write the data plumbing (the list under "Stage 2 universe and data"). It will change `backtest/`, so the
   pinned `backtest/` tree will no longer match.
2. **Publish the plumbing diff as its own commit, pushed before any Stage 2 output is produced.** It may not
   change a rule, cutoff, score, selection step, composite, baseline, verdict criterion or delisting treatment.
3. On that commit, run `.venv/bin/python scripts/check_stage1_reproduction.py`. Given the Stage 1 universe and
   inputs it must report every Stage 1 output byte-identical to `docs/stage1_reproduction.sha256`. Do not
   use `--record`. A difference in outputs with identical inputs blocks Stage 2 until the code is fixed.
4. Only then run Stage 2, from that commit, and report its hash.

The check needs the Stage 1 caches as they were: keep `data/local/backtest/` and `data/cache/sec_facts/`
unchanged, and put Stage 2 prices and companyfacts in separate directories (`--facts-dir`).

**Rule for changes:** any change made after seeing Stage 2 results (rule, cutoff, score, selection,
composite, baseline, verdict criterion, universe or data treatment) is a new trial. Report it as such,
show the frozen result next to it, and add its configurations to N.

## What Stage 1 already showed (survivors only, not evidence)

Walk-forward pick minus baseline, test year-ends 2017-2022, percentage points [90% CI]:

| against | 3y score | 3y excess return |
|---|---|---|
| all eligible, equal weight | +11.1 [-0.4, +22.5] | +11.8 [+2.6, +21.0] |
| VTI | +5.9 [-7.7, +19.5] | +10.7 [+0.1, +21.2] |

All four verdicts: can't tell. PBO 0.47 (monthly Sharpe; 0.18 on the selection score); DSR 0.04 at N = 394. Earlier builds of this
analysis gave a lead of +2.2 over equal weight. The design was changed between builds after results were seen.

**Stage 2 is not an independent sample.** It covers the same calendar years, the same market regime and many
of the same companies. It removes (most of) the survivorship bias; it does not undo the design choices made
on Stage 1. Only year-ends after 2026 are untouched.

## Rule registry (`backtest/factors.py`)

Each cutoff is one configuration. Statuses are PASS / FAIL / UNKNOWN / N/A; only PASS names are held.

| rule | tier | cutoffs | safety | composite leg | source | definition grade |
|---|---|---|---|---|---|---|
| D2_history | gate | 4.9, 9.9 | yes |  | current rule (IPS v0.8 rule 9, config/policy.toml) | owner's rule or stage 1 variant |
| D3_drawdown | gate | -0.5, -0.6, -0.7 | yes |  | current rule (IPS v0.8 rule 9, config/policy.toml) | owner's rule or stage 1 variant |
| G1_quarter_growth | gate | 0.1, 0.15, 0.2 |  | g1_q | current rule (IPS v0.8 rule 9, config/policy.toml) | owner's rule or stage 1 variant |
| G1_ttm_growth | gate | (0.07, 0.05), (0.1, 0.07), (0.15, 0.1) |  | g1_ttm | stage 1 alternative | owner's rule or stage 1 variant |
| G2_profit | gate | quarter, ttm | yes |  | current rule (IPS v0.8 rule 9, config/policy.toml) | owner's rule or stage 1 variant |
| G3_sbc | warning | 0.05, 0.1, 0.15 | yes |  | current rule (IPS v0.8 rule 9, config/policy.toml) | owner's rule or stage 1 variant |
| G3_share_cagr | warning | 0, 0.01, 0.02 | yes |  | stage 1 alternative | owner's rule or stage 1 variant |
| G5_debt | warning | 1.5, 2.5, 3.5 | yes |  | current rule (IPS v0.8 rule 9, config/policy.toml) | owner's rule or stage 1 variant |
| G4_fcf_yield | context | 0.03, 0.04, 0.05 |  | fcf_sbc_yield | stage 1 alternative | owner's rule or stage 1 variant |
| GP_A | context | 0.3, 0.5, 0.7 |  | q_gpoa | Novy-Marx (2013): fiscal-year (10-K) gross profit / total assets | DOC [S25], fiscal-year |
| GP_A_ttm | context | 0.3, 0.5, 0.7 |  |  | variant: trailing four quarters / latest-quarter assets | variant of GP_A: trailing four quarters over latest assets |
| momentum_12_1 | context | 0.3, 0.5, 0.7 |  | mom | Jegadeesh-Titman (1993); Carhart (1997) | DOC [S12] |
| low_vol_12m | context | 0.3, 0.5, 0.7 |  | neg_vol | Blitz-van Vliet (2007) | EXCERPT [S19] |
| low_beta_60m | context | 0.3, 0.5, 0.7 |  | neg_beta | Frazzini-Pedersen (2014) | DOC [H2]; long-only 60m beta is a simplification |
| dividend_streak | context | 5, 10 |  | div_streak | Nasdaq Dividend Achievers | UNVERIFIED (not a rule in that file) |
| piotroski_F | context | 7, 8 |  | f_score | Piotroski (2000) [H4] | DOC [H4] |
| piotroski_value | context | 7, 8 |  |  | Piotroski (2000) [H4] | DOC [H4] |
| magic_formula | context | 30, 50 |  | magic | Greenblatt [H5][H6] | screener DOC [H5]; ratio formulas EXCERPT [H6] |
| book_to_market | context | 0.7, 0.8 |  | bm | Fama-French HML [S21][S22] | DOC [S21][S22] |
| value_momentum | context | 0.7, 0.8 |  |  | Asness-Moskowitz-Pedersen (2013) [S12] | DOC [S12] |
| op_profitability | context | 0.7, 0.8 |  | op_prof | Fama-French RMW [S22] | DOC [S22] |
| qmj_profitability | context | 0.7, 0.8 |  | qmj_prof | AQR QMJ, profitability leg [H1] | DOC [H1]; one leg of QMJ only |
| msci_momentum | context | 0.7, 0.8 |  | msci_mom | MSCI Momentum [S9] | DOC [S9] |
| msci_quality | context | 0.7, 0.8 |  | msci_quality | MSCI Quality [S7] | DOC [S7] |
| dividend_growers | context | 0.15, 0.25 |  |  | S&P U.S. Dividend Growers, VIG [S14][S15] | EXCERPT [S14] |
| vanguard_momentum | context | 0.7, 0.8 |  | vanguard_mom | Vanguard VFMO [S2] | DOC [S2]; weights and frequency UNVERIFIED (not disclosed) |
| crsp_value | context | 0.7, 0.8 |  | crsp_value | CRSP/Morningstar value, VTV [S23] | DOC [S23]; forward earnings omitted |
| dividend_100 | context | 100, 200 |  |  | Dow Jones U.S. Dividend 100, SCHD [S18] | EXCERPT [S18]; 5-year growth formula UNVERIFIED |

Six more configurations: the current gate set, the proposed gate set, the equal-weight composite, the
chosen-legs composite, the shrunk-weights composite, and floors + equal-weight composite. Total: **74**.

## Score and selection (`backtest/select.py`)

- Holdings: equal weight, formed at each year-end from facts filed and prices dated on or before it.
- Window: first trading day after year-end t to first trading day after year-end t + 3
  (`backtest/outcomes.py`, `forward_return`).
- Score = mean 3y total return minus VTI, minus 1 x the share of names at or below -40%.
  A configuration holding nothing scores as VTI (0).
- Training lag: 3 years. The pick at year-end Y uses year-ends up to Y - 3 only.
- At least 3 training year-ends. MIN_NAMES = 10: a configuration holding fewer names in any
  training year-end cannot be picked.
- The pick is the highest mean yearly training score; ties go to the earlier configuration in `configs()`.

## Composites and floors

- Per year-end percentile ranks of each leg, clipped to 5%-95%, turned into normal
  z-scores; a name needs 3 legs; the top third is held.
- Equal weight across legs is the default. "Chosen": equal weight on legs whose top third beat holding
  everything on past year-ends. "Shrunk": 0.5 x equal + 0.5 x past-edge-proportional. No history or no
  positive edge: equal weight.
- Floors: for each safety rule, the cutoff whose passers blew up least relative to failers on past
  year-ends; unused if it never reduced blowups. PASS or N/A clears a floor.

## Baselines

All eligible names equal weight (primary), VTI, the current gate set, and the equal-weight composite.

## Verdict

Four verdicts: against all-eligible equal weight and against VTI, each on score and on excess return.

- "yes": mean difference (pick minus baseline) > 0, its whole 90% interval above zero, PBO < 0.5, DSR > 0.95,
  where PBO is the worse (higher) of the two versions below.
- "no": mean difference <= 0.
- otherwise "can't tell".

The score charges single-name blowups to stock portfolios only; VTI is charged nothing.

- **Bootstrap:** circular block bootstrap over test year-ends, block 3, 10,000 resamples,
  seed 20261231, percentiles 5 and 95.
- **PBO** (Bailey et al. 2017, CSCV), two versions, both pre-registered:
  (a) on the selection score with the MIN_NAMES rule applied inside each in-sample half, S = 10;
  (b) on monthly Sharpe of excess return over VTI, S = 16.
  **The verdict uses the higher of (a) and (b).** If one cannot be computed (too few year-ends), the other is
  used and this is stated. Sensitivity S = 8, 10, 12, 14, 16 where there are enough periods. History: (b) was
  primary at first; (a) was made primary after results had been seen (a review asked), and it is the lower of
  the two, hence the worse-of rule.
- **DSR** (Bailey and Lopez de Prado 2014): of the latest year-end's pick, on its full monthly excess return
  over VTI, with **N = every configuration ever tried, currently 394** (45 + 65 + 65 + 71 + 74 + 74). The variance
  of Sharpe ratios is taken across the configurations of the run. Running this unchanged spec on Stage 2 keeps
  N = 394; anything new is added to it. N is an upper bound on distinct ideas (builds repeat most
  configurations). The delisting build changed no Stage 1 result and is not counted. Two reruns on Stage 1
  varied only the selection rule (MIN_NAMES 10, 5, 1; training lag 3 and 4) and are not in N.

## Delisting returns (`backtest/delisting.py`, `backtest/outcomes.py`)

Decided before any Stage 2 data existed in this analysis. Sources: Shumway, T. (1997), "The delisting bias in
CRSP data", *Journal of Finance* 52(1), 327-340; Shumway, T. and Warther, V. (1999), "The delisting bias in
CRSP's Nasdaq data and its implications for the size effect", *Journal of Finance* 54(6), 2361-2379.

A dead name never drops out of its cohort. A series is delisted when it ends more than 10 days before VTI's.

- **Performance-related** if any of: the symbol gained a Q suffix; it moved to OTC or PINK; the last
  (unadjusted, where available) price was below $1; it fell more than 50% over its last 60 trading days.
  The position ends at the last price x (1 - 30%).
- **Merger or acquisition** otherwise. The position ends at the last price.
- `select_report.md` counts names per classification path: Q suffix, OTC or PINK, last price < $1, fell over
  50% in 60 days, and no signal (treated as merger). A name meeting several signals is counted under each.
- Proceeds go into VTI for the rest of the window. Classification and evidence are written per name
  (`select_delistings.csv`, and `log.csv` for stage 1).
- A name whose series ends between the year-end and the entry day enters at its last price.
- **Pre-registered sensitivities** (performance haircut 0% and 100%; proceeds to cash at 0% instead of VTI;
  all unclassified delistings treated as performance, -30%, which matters where symbol and exchange are missing)
  are reported next to the main case. The main result and the verdicts are the -30% / VTI case. They are not
  counted in N.

The -30% figure is Shumway's estimate for NYSE/AMEX; Shumway and Warther put Nasdaq's near -55%, which the
0% and -100% cases bracket. This change alters no Stage 1 result (no series there ends early), so N is unchanged.

## Known proxies and gaps

- QMJ: the profitability leg only (no Ohlson score or CPI, no growth leg).
- BAB: long-only low 60-month monthly beta, not the published leveraged construction.
- Piotroski: untagged long-term debt is zero; share issuance is read from diluted share counts.
- Magic Formula: no accounting adjustments; working capital excludes cash, short-term investments and
  current debt, floored at zero.
- MSCI quality: latest-quarter debt; EPS is net income over diluted shares. MSCI momentum: risk-free rate 0.
- Vanguard momentum: three signals weighted equally, VTI as the benchmark.
- CRSP value: no forward earnings; latest fiscal year in place of the last four quarters.
- VIG and Dividend 100: no liquidity floor, caps or membership history; thresholds seen only as search
  excerpts. Dividends are implied from adjusted over split-adjusted closes and include specials.
- CRSP investability screens: not built.
- Sector exclusions use today's sector labels, which cover only part of the universe.
- G4 (PEG) and G6 (beats) are untested.
- dividend_growers and dividend_100 count missing inputs as FAIL. Dividend 100's two cutoffs nearly coincide.
- Monthly series: monthly rebalancing within the year, no costs or taxes.
- A series that ends for vendor reasons (an unmapped ticker change) with no performance signal is treated as
  a merger.

## Stage 2 universe and data: fixed before the plumbing was written

**Primary universe (one only):** `universe_history.large_universe(Y)` with its default cutoff (public float at
least $5B, filed by 31 December of Y - 1), intersected with D1 (market cap at least $10B at year-end Y - 1)
where the market cap can be computed. Where it cannot, the name is **kept**, D1 is UNKNOWN, and the number of
such names is reported per year.

**Years:** entries `large_universe(Y)` for Y = 2013 to 2025, that is year-ends t = Y - 1 = 2012 to 2024. 3y
outcomes are used through t = 2022 only. Price series are truncated at 2026-12-31, even if the run happens
later, so no further window can finish.

Data plumbing, as specified before it was written (`backtest/stage2.py`; see the deviations below):

1. The Q-suffix and OTC/PINK signals need each name's last symbol and exchange (`final_symbol`, `exchange` in
   the company mapping). `large_universe` does not return an exchange. Where they are missing, only the price
   signals and the ticker itself are used; report how many names that affects. Vendor delisting returns are
   missing, so bankruptcy losses may still be understated.
2. **Names with no price series at all** (no ticker match, or nothing cached) cannot be held. Count and report
   them per year. **A year whose missing-price names exceed 5% of its cohort is flagged** next to every result
   that uses it: dead companies are the likeliest to be missing, so survivorship remains there.
3. Market cap, dividends and the price-only MSCI momentum need unadjusted closes. Where they are not
   available, the dependent rule is UNKNOWN; report coverage per rule and year.
4. Report the count before and after the D1 intersection per year.

## Deviations made before any Stage 2 output existed

Made on 2027-01-01, after review of the plumbing and before any Stage 2 panel, return or result was produced.
Only universe metadata (names, delisting flags, SIC codes) was read to get the counts.

**1. Banks and insurers are detected from SEC SIC codes.** The first version relied on today's sector labels,
which exist only for companies still in today's universe, so most dead banks and insurers would have been
scored as ordinary companies (debt, cash-flow and yield rules applied to them). Now, in Stage 2:

- banks: SIC 6020-6036 (commercial banks and savings institutions, including 6021, 6022, 6035, 6036);
- insurers: SIC 6311-6399 (insurance carriers);
- source: U.S. Securities and Exchange Commission, Division of Corporation Finance, Standard Industrial
  Classification (SIC) Code List (sec.gov);
- credit agencies and other finance codes (61xx, 6099) and insurance agents and brokers (6411) are scored
  normally, as `config/policy.toml` does for the live screen (only banks and insurance are N/A there);
- where a company has no SIC code (4 of 1,357) the Stage 1 detection is used.

Of the 1,357 companies in the pre-registered cohorts, 97 are banks or insurers by these ranges, 35 of which
have today's finance label; 21 of the 357 that delisted are among the 97. Wider ranges (banks 6020-6199,
insurers 6311-6411) would give 119, 24 delisted; they were not used, for the reason in the third bullet.

**The SIC code is the latest one the SEC shows, not the one in force at each year-end.**

**Pre-registered sensitivity:** today's-sector detection, as in Stage 1
(`--bank-detection sector` on `backtest.run` and `backtest.select`, written to its own directory). Report it
next to the main result; the verdicts come from the SIC run. It is not counted in N. Stage 1 is unchanged.

**2. The 5% missing-data flag also counts the dead.** Its numerator is names with no price series plus names
whose series ended before the year-end (they cannot be entered and have no outcome), per year-end, for years
used in training as well as in testing. Series that start after the year-end, and gaps, are counted and
reported apart.
