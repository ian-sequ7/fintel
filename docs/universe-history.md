# Point-in-time large-company universe

A list of US companies that were large in past years, including ones that later delisted,
mapped to Tiingo price tickers. Outputs stay in `data/local/universe_history/` (gitignored).

```python
from universe_history import large_universe, load_prices

entries = large_universe(2015)   # large as known on 31 December 2014
prices = load_prices(entries[0])  # [(date, adjClose)], empty until fetched
```

`large_universe(year, cutoff=None)` is the universe for decisions made during `year`: each
company's newest public float that was filed on or before the cutoff (default 31 December
of `year - 1`), no more than two years old, and at least the threshold. Filing dates come
from EDGAR's quarterly filing index.

`name` (the newest filed one), `delisted`, `last_price_date`, `first_price_date` and the ticker
match are built with later information. They locate price data and must never be inputs to a decision.

## Run order

From the repo root. `.env` supplies `FINTEL_SEC_CONTACT` and `FINTEL_TIINGO_KEY`.

| Step | Command | Time (estimate) | Quota |
|---|---|---|---|
| 1 | `.venv/bin/python scripts/universe_history_fetch_frames.py` | 5-15 min | SEC: 112 frames, about 60 filing indexes, 1 or more per large filer |
| 2 | `.venv/bin/python scripts/universe_history_build.py` | under 1 min | none |
| 3 | Check `review.csv`, add decisions to `overrides.csv`, rerun step 2 | manual | none |
| 4 | `.venv/bin/python scripts/universe_history_fetch_prices.py --dry-run` | seconds | none |
| 5 | `.venv/bin/python scripts/universe_history_fetch_prices.py --delisted-only` | up to 9 h | 1 symbol per ticker |
| 6 | the same without `--delisted-only`, once a month until none are left | up to 9 h per run | 400 symbols per month |

Expect roughly 1,200 to 1,800 symbols in total. This is unverified: it assumes about 1,000
US companies above a $5B float in a recent year, plus turnover across 14 years. Step 2
prints the real count. Step 5 can use up the month's 400 symbols; step 6 then waits for the
next calendar month. The fetcher stops at 400 unique symbols per run and
per calendar month (the free plan allows 500, and the refresh CI shares the key;
`--max-symbols` cannot exceed 500), at 45
requests per hour and 900 per day. It records usage in `tiingo_ledger.json`, so restarts
do not reset the limits. The ledger does not see CI usage.

## Where to run

Run every command from your main checkout of the repo (not a secondary worktree). The Tiingo ledger and caches live in that
checkout's `data/local/universe_history/`; another checkout would start its own ledger and
overrun the quota. From elsewhere, pass `--data-dir` or export `FINTEL_UNIVERSE_DATA_DIR`
in the shell (`.env` is read too late for it) to point at that same directory.

## Second pass: dead companies and living prices

After the first delisted-only Tiingo download has finished. `.env` also supplies
`FINTEL_ALPHAVANTAGE_KEY`.

| Step | Command | Quota |
|---|---|---|
| 1 | `.venv/bin/python scripts/universe_history_fetch_frames.py` | SEC only; adds former names to cached submissions |
| 2 | `.venv/bin/python scripts/universe_history_fetch_av.py` | 1 Alpha Vantage request |
| 3 | `.venv/bin/python scripts/universe_history_build.py` | none; warns if step 1 was skipped |
| 4 | `.venv/bin/python scripts/universe_history_fetch_prices.py --delisted-only` | Tiingo, new dead matches only |
| 5 | `.venv/bin/python scripts/universe_history_crosscheck.py` | Tiingo, up to 60 symbols (about 1.5 h) |
| 6 | `.venv/bin/python scripts/universe_history_fetch_yahoo.py` | Yahoo, no key (about 20 min, estimate) |

After each fetch, an entry whose every downloaded series was rejected is unmatched in
`universe.json` (`rejected_ticker`, `rejected_because`). Delete its price file and rebuild to
retry.

`fetch_prices.py --living-sample 60` does the Tiingo half of step 5 on its own: delisted
companies first, then the sample. With Yahoo covering living companies, step 6 of the first
table (all living companies from Tiingo) is no longer needed.

## Price sources

`load_prices` reads delisted companies from Tiingo. Living companies are read from Yahoo
(from 2000, never before the entry's `first_price_date`), falling back to a Tiingo cache if
there is no usable Yahoo series. `price_source(entry)` says which was used. `adjClose` is
Yahoo's `Adj Close`, adjusted for splits and dividends like Tiingo's, so living and dead
companies are both on a total-return basis. `config/policy.toml [history_start]` applies to
both fetchers and to `load_prices`.

The cross-check samples 60 living companies spread over size and decade of listing. A series
agrees only if at least 98% of days are within 0.5% (as traded, split-adjusted and
dividend-adjusted), at least 98% of 1-year and 3-year total returns are within 1% and 2%,
neither source lacks more than 2% of the other's days, and split dates match. The check fails
if more than 5% of compared series disagree or fewer than 90% of the sample can be compared.

## Alpha Vantage matches

For companies with no ticker, a row is accepted when:

- it has the same name apart from the legal form, or a former SEC name the company still held
  at its final delisting;
- it delisted within 90 days of the company's final Form 25 or last float filing, in or after
  the last float year; and
- its IPO date is no later than the first SEC year.

These go to review: a former name given up before the final delisting; a merely similar name
(Holdings, Group); a symbol that any other row of any asset type also uses; two fitting rows;
Tiingo dates that do not fit; and a symbol that differs from the cover page's.

## How tickers are matched

In order: `overrides.csv`; SEC `company_tickers.json` (current); `dei:TradingSymbol` on the
last cover page; the ticker prefix of the last filing's XBRL schema file; and a guess from
the company name. Every match must have a Tiingo date range covering the company's filing
years, which rejects most reused tickers. Only the primary common-stock symbol is used.

These go to review and need an override: a file-name prefix or a name guess; a bankruptcy
`Q` symbol that is not on OTC or PINK; a listing running more than two years past the last
SEC year for a company with no current ticker; a symbol with several fitting listings; and
a listing claimed by two CIKs.

`overrides.csv` has columns `cik,ticker`. A blank ticker rejects the company's match.

A mistyped override (unknown CIK or symbol) stops the build.

A series that does not cover both its listing dates and the company's filing years is marked
`mismatch`, and `load_prices` returns nothing for it. `mismatch` and `empty` results are
cached permanently. To retry one, delete `prices/<SYMBOL>_<start>.json` and rerun step 5 or 6.

Dated SEC evidence, from each unresolved filer's submissions JSON, also accepts:

- a file-name prefix whose listing ends within 10 days of a Form 25;
- a name match, only if the symbol is the name's initials or starts its first word, ending
  within 10 days of a Form 25;
- partial coverage: SEC's current ticker, still listed, whose history starts within 200 days
  of a name change or exchange registration. Prices start there; earlier years have none.

A file-name prefix that another filer's files also carry stays in review.

## Filing errors and funds

Many floats are filed 1,000 times too large. Years are checked oldest first. A value within
10 times a recent accepted float is taken as filed. Otherwise it is an error if it exceeds 50
times total assets, or 100 times the filer's other floats and 5 times assets (assets from
within 18 months of the float date). An error is divided by 1,000 (or 1,000,000) when that fits the
neighbouring years and assets, and dropped when it does not. Earlier years are used first;
where there are none, later years are, which leaks later information into the cleaning. Step 2
prints how many checks did that. Smaller errors survive.

Commodity and crypto trusts (SIC 6221) are excluded. Tracking-stock filers (a hand list in
`config.py`) and listings whose symbol Tiingo now serves from a later listing stay in review.

## Known biases

- The frames API keeps the latest-filed value per period. An amended float carries the
  amendment's filing date, so the company is hidden until then.
- A float with no filing date in the index is hidden; step 2 prints how many.
- Delisting returns are missing: a series ends at the last traded price, so losses in
  bankruptcy are understated and merger payouts after the last trade are not counted.
- Dead companies with several share classes get one ticker, and it may not be the main class.
- Companies without an accepted match stay in the universe with `ticker=None`. Count them:
  they are more likely to be dead than alive.
- Only 10-K filers report public float, so foreign (20-F) companies are absent.
- Float excludes insider holdings, so founder-controlled companies can miss the $5B cut.
- XBRL starts around 2009-2011 and early years are thinner. Unit errors the asset check cannot see survive.
- A company that changed CIK in a reorganization appears as two entries.
- The date check cannot catch a reused ticker whose new holder also covers the years.
