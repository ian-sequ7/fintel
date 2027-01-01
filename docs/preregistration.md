# Pre-registration: Stage 2 rule and cutoff selection (survivorship-free universe)

Frozen 2027-01-01, before any Stage 2 return has been computed by this analysis.

**Code:** git tree `8efe29396d0e0ee54185dc697653b49af21569fc` for `backtest/` (check with `git rev-parse HEAD:backtest`; identical to local commit ca6d6c4 before squashing). The code is the spec; where this
text and the code differ, report it as a deviation.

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
- Proceeds go into VTI for the rest of the window. Classification and evidence are written per name
  (`select_delistings.csv`, and `log.csv` for stage 1).
- A name whose series ends between the year-end and the entry day enters at its last price.
- **Pre-registered sensitivities** (performance haircut 0% and 100%; proceeds to cash at 0% instead of VTI)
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

## Stage 2 universe and data: fixed now, NOT yet implemented

Universe: `universe_history.large_universe(year = t + 1)` for year-end t. The following data plumbing is
still needed. It must be written before Stage 2 returns are looked at, and must not change any rule above.

1. The Q-suffix and OTC/PINK signals need each name's last symbol and exchange (`final_symbol`, `exchange` in
   the company mapping). `large_universe` does not return an exchange. Where they are missing, only the price
   signals and the ticker itself are used; report how many names that affects. Vendor delisting returns are
   missing, so bankruptcy losses may still be understated.
2. Entries without a ticker or price series are excluded; report their count per year.
3. Market cap, dividends and the price-only MSCI momentum need unadjusted closes. Where they are not
   available, the dependent rule is UNKNOWN; report coverage per rule and year.
4. The membership threshold is that module's public-float cut, not the $10B market-cap rule D1. Report both
   counts and apply D1 where market cap can be computed.
