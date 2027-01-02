"""Settings for the point-in-time large-company universe."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Gitignored (data/local/). The Tiingo ledger lives here, so every checkout must use one directory.
DATA_DIR = Path(
    os.environ.get("FINTEL_UNIVERSE_DATA_DIR")
    or ROOT / "data" / "local" / "universe_history"
).expanduser()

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

# Public float filed in the wrong units (usually 1,000 times too large).
CONTINUITY = 10  # within this multiple of a recent accepted float: taken as filed
NEIGHBOUR_MULTIPLE = 100  # this far above the filer's other floats is suspect ...
NEIGHBOUR_ASSET_MULTIPLE = 5  # ... and an error if also this many times total assets
ANY_ASSET_MULTIPLE = 50  # this far above total assets is an error on its own
SCALE_FACTORS = (1e3, 1e6)  # filed in thousands or millions instead of dollars
RESCALE_BAND = 30  # a rescaled value must be this close to the neighbours
ASSET_WINDOW_DAYS = 550  # balance sheets this close to the float date

# Filers whose float covers tracking stocks, so no one series is the company (hand list).
TRACKING_STOCK_CIKS = {
    1560385,  # Liberty Media
    1355096,  # Liberty Interactive / Qurate / QVC Group
    1570585,  # Liberty Global (LiLAC tracking shares 2015-2017)
}

DELISTING_DAYS = 10  # Form 25 filing date vs the listing's last price date
RENAME_DAYS = (
    200  # name change or exchange registration vs the listing's first price date
)
COMMODITY_FUND_SIC = (
    "6221"  # gold, bitcoin and commodity trusts file 10-Ks; not companies
)

# Alpha Vantage LISTING_STATUS (free tier, about 25 requests a day).
AV_MAX_REQUESTS = 10
AV_DELIST_DAYS = 90  # delisting date vs the Form 25 or last float filing date

# Yahoo prices for companies that are still listed.
YAHOO_START = "2000-01-01"
YAHOO_PAUSE = 0.5  # seconds between symbols

# Yahoo vs Tiingo cross-check, set before any comparison was run.
CROSSCHECK_SAMPLE = 60
CROSSCHECK_PRICE_TOLERANCE = 0.005  # a day agrees when the closes are within 0.5%
CROSSCHECK_SERIES_MIN_SHARE = 0.98  # share of agreeing days for a series to agree
CROSSCHECK_MIN_DAYS = 250
CROSSCHECK_MAX_BAD_SERIES = 0.05  # share of compared series allowed to disagree
CROSSCHECK_MIN_COMPARED = 0.9  # share of the sample that must be comparable
CROSSCHECK_MAX_MISSING = 0.02  # share of the other source's days either may lack
CROSSCHECK_RETURNS = {
    252: 0.01,
    756: 0.02,
}  # window in trading days: total-return tolerance


def history_start(symbol: str, end: str) -> str | None:
    """policy.toml [history_start]: earlier vendor data under the symbol is another security.

    Only for a series that reaches the date, so an older company that used the symbol keeps
    its history.
    """
    policy = tomllib.loads((ROOT / "config" / "policy.toml").read_text())
    start = policy.get("history_start", {}).get(symbol)
    return start if start and start <= end else None
