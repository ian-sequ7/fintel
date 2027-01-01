"""Settings for the point-in-time large-company universe."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "local" / "universe_history"  # gitignored (data/local/)

YEARS = range(2012, 2026)
FLOAT_THRESHOLD = 5e9  # public float proxy for market cap >= $10B
FLOAT_MAX = 6e12  # larger values are unit errors in the filing
FLOAT_LISTED_MIN = 1e6  # smaller floats do not show the company was still listed
ACCEPT_CONFIDENCE = 0.75
# A listing this many years past the last SEC year, for a CIK with no current ticker, needs review.
RUNS_PAST_YEARS = 2
DELISTED_AFTER_DAYS = 30  # a listing this stale in Tiingo has ended
# A float fact older than this at the cutoff no longer describes the company.
FACT_MAX_AGE_DAYS = 730

PLAN_SYMBOLS = 500  # Tiingo free plan: unique symbols per month
MAX_SYMBOLS = 400  # below the plan limit because CI shares the key
MAX_PER_HOUR = 45
MAX_PER_DAY = 900

# Public float filed in the wrong units (often 1,000 times too large), judged against the
# filer's own largest total assets.
SCALE_GAP = (
    100  # a jump this large between a filer's sorted floats marks the upper group
)
GAP_ASSET_MULTIPLE = 20  # upper-group value above this multiple of assets is an error
ANY_ASSET_MULTIPLE = 50  # any value above this multiple of assets is an error

DELISTING_DAYS = 10  # Form 25 filing date vs the listing's last price date
RENAME_DAYS = (
    200  # name change or exchange registration vs the listing's first price date
)
COMMODITY_FUND_SIC = (
    "6221"  # gold, bitcoin and commodity trusts file 10-Ks; not companies
)
