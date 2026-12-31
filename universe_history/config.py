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

MAX_SYMBOLS = 400  # Tiingo free plan allows 500 unique per month; CI shares the key
MAX_PER_HOUR = 45
MAX_PER_DAY = 900
