# Point-in-time large-company universe

A list of US companies that were large in past years, including ones that later delisted,
mapped to Tiingo price tickers. Outputs stay in `data/local/universe_history/` (gitignored).

```python
from universe_history import large_universe, load_prices

entries = large_universe(2015)   # public float >= threshold, dated in 2015
prices = load_prices(entries[0])  # [(date, adjClose)], empty until fetched
```

The float is published after its date: a decision made during year Y should use
`large_universe(Y - 1)`.

## Run order

From the repo root. `.env` supplies `FINTEL_SEC_CONTACT` and `FINTEL_TIINGO_KEY`.

| Step | Command | Time (estimate) | Quota |
|---|---|---|---|
| 1 | `.venv/bin/python scripts/universe_history_fetch_frames.py` | 5-15 min | SEC: 56 frames plus 2-4 requests per unresolved filer |
| 2 | `.venv/bin/python scripts/universe_history_build.py` | under 1 min | none |
| 3 | Check `review.csv`, add decisions to `overrides.csv`, rerun step 2 | manual | none |
| 4 | `.venv/bin/python scripts/universe_history_fetch_prices.py --dry-run` | seconds | none |
| 5 | `.venv/bin/python scripts/universe_history_fetch_prices.py --delisted-only` | up to 9 h | 1 symbol per ticker |
| 6 | the same without `--delisted-only`, once a month until none are left | up to 9 h per run | 400 symbols per month |

Step 2 prints the real symbol count. The fetcher stops at 400 unique symbols per run and
per calendar month (the free plan allows 500, and the refresh CI shares the key), at 45
requests per hour and 900 per day. It records usage in `tiingo_ledger.json`, so restarts
do not reset the limits. The ledger does not see CI usage.

## How tickers are matched

In order: `overrides.csv`; SEC `company_tickers.json` (current); `dei:TradingSymbol` on the
last cover page; the ticker prefix of the last filing's XBRL schema file; and a guess from
the company name. Every match must have a Tiingo date range covering the company's filing
years, which rejects most reused tickers. Guesses score at most 0.5 and are never accepted
without an override. Tiingo's list has no company names, so the guess is weak.

`overrides.csv` has columns `cik,ticker`. A blank ticker rejects the company's match.

A downloaded series that does not cover its listing dates is marked `mismatch` and
`load_prices` returns nothing for it.

## Known biases

- Delisting returns are missing: a series ends at the last traded price, so losses in
  bankruptcy are understated and merger payouts after the last trade are not counted.
- Dead companies with several share classes get one ticker, and it may not be the main class.
- Companies without an accepted match stay in the universe with `ticker=None`. Count them:
  they are more likely to be dead than alive.
- Only 10-K filers report public float, so foreign (20-F) companies are absent.
- Float excludes insider holdings, so founder-controlled companies can miss the $5B cut.
- XBRL starts around 2009-2011 and early years are thinner. Unit errors below $6T survive.
- A company that changed CIK in a reorganization appears as two entries.
- The date check cannot catch a reused ticker whose new holder also covers the years.
