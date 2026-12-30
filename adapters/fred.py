"""
FRED (Federal Reserve Economic Data) adapter.

Provides macroeconomic indicators:
- GDP, Unemployment rate, Inflation
- Interest rates (Fed Funds, Treasury yields)
- Leading indicators

Uses CSV endpoint (no API key required).
"""

import csv
import urllib.parse
import urllib.request
import urllib.error
from dataclasses import dataclass
from datetime import datetime
from io import StringIO

from domain import Observation, Category
from ports import FetchError
from config import get_settings

from .base import BaseAdapter


@dataclass
class MacroIndicator:
    """Typed macro indicator data."""

    series_id: str
    name: str
    value: float
    date: datetime
    unit: str


# Key FRED series for macro analysis. WILL5000PR (Wilshire) and GOLDAMGBD228NLBM (LBMA gold)
# were dropped: FRED's CSV endpoint returns 404 for both (no longer published).
MACRO_SERIES = {
    # Labor market (4)
    "UNRATE": ("Unemployment Rate", "%"),
    "PAYEMS": ("Nonfarm Payrolls", "Thousands"),
    "ICSA": ("Initial Jobless Claims", "Count"),
    "JTSJOR": ("Job Openings Rate", "%"),
    # Inflation (3) - Note: Index values have YoY change calculated separately
    "CPIAUCSL": ("CPI (Inflation)", "Index"),
    "CPILFESL": ("Core CPI (ex food & energy)", "Index"),
    "PCEPI": ("PCE Price Index", "Index"),
    "T5YIE": ("5-Year Inflation Expectations", "%"),
    # GDP & Production (2)
    "GDP": ("Gross Domestic Product", "Billions USD"),
    "INDPRO": ("Industrial Production", "Index"),
    # Interest Rates & Yield Curve (5)
    "FEDFUNDS": ("Federal Funds Rate", "%"),
    "DFEDTARU": ("Fed Target Range, Upper", "%"),
    "DFEDTARL": ("Fed Target Range, Lower", "%"),
    "DGS10": ("10-Year Treasury Yield", "%"),
    "DGS2": ("2-Year Treasury Yield", "%"),
    "T10Y2Y": ("10Y-2Y Treasury Spread", "%"),
    "T10Y3M": ("10Y-3M Treasury Spread", "%"),
    # Credit & Risk Spreads (4)
    "BAMLH0A0HYM2": ("High Yield Spread", "%"),
    "BAMLC0A4CBBB": ("BBB Corporate Spread", "%"),
    # TEDRATE removed 2026-12-21: discontinued by FRED (last obs 2022-01-21).
    "VIXCLS": ("VIX Volatility Index", "Index"),
    # Financial Stress (1)
    "STLFSI4": ("St. Louis Fed Financial Stress Index", "Index"),
    # Recession Indicators (2)
    "SAHMREALTIME": ("Sahm Rule Recession Indicator", "Percentage Points"),
    "RECPROUSM156N": ("Recession Probability", "%"),
    # Consumer (2)
    "UMCSENT": ("Consumer Sentiment", "Index"),
    "RSXFS": ("Retail Sales", "Millions USD"),
    # Consumer Credit Health (1)
    "DRCCLACBS": ("Credit Card Delinquency Rate", "%"),
    # Housing (4)
    "HOUST": ("Housing Starts", "Thousands"),
    "MORTGAGE30US": ("30-Year Mortgage Rate", "%"),
    "CSUSHPINSA": ("Case-Shiller Home Price Index", "Index"),
    "DRSFRMACBS": ("Mortgage Delinquency Rate", "%"),
    # Commodities (2)
    "DCOILWTICO": ("WTI Crude Oil Price", "USD/Barrel"),
    "DCOILBRENTEU": ("Brent Crude Oil Price", "USD/Barrel"),
    # Debt & Credit (1)
    # CMDEBT: Households and Nonprofit Organizations; Debt Securities and Loans; Liability, Level
    # (millions USD, quarterly). Replaces BOGZ1FL073164003Q, which is the NYSE Composite index level.
    "CMDEBT": ("Household Debt", "Millions USD"),
    # Global & Currency (2)
    "DTWEXBGS": ("Trade Weighted Dollar Index", "Index"),
    "BOPGSTB": ("Trade Balance", "Millions USD"),
    # Fed Balance Sheet (1)
    "WALCL": ("Fed Balance Sheet", "Millions USD"),
}

# Series that need YoY change calculation (index-based inflation measures)
INFLATION_INDEX_SERIES = {"CPIAUCSL", "CPILFESL", "PCEPI"}


def _calculate_yoy_change(data: list[tuple[str, str]]) -> float | None:
    """Calculate year-over-year percentage change from historical data."""
    if len(data) < 13:  # Need at least 13 months of data
        return None

    try:
        current_value = float(data[-1][1])
        # Find value from ~12 months ago (monthly data)
        year_ago_value = float(data[-13][1])

        if year_ago_value <= 0:
            return None

        return ((current_value - year_ago_value) / year_ago_value) * 100
    except (ValueError, IndexError):
        return None


class FredAdapter(BaseAdapter):
    """
    FRED macroeconomic data adapter.

    Uses CSV endpoint - no API key required.
    """

    BASE_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"

    @property
    def source_name(self) -> str:
        return "fred"

    @property
    def category(self) -> Category:
        return Category.MACRO

    @property
    def reliability(self) -> float:
        return 0.95  # Official government data

    def _request_csv(self, series_id: str) -> list[tuple[str, str]]:
        """Fetch a series' full history as (date, value) pairs.

        Uses the official JSON API when FINTEL_FRED_KEY is set; otherwise the
        keyless CSV endpoint, which throttles bursts by returning HTML error
        pages, so requests are paced and retried with backoff.
        """
        import json
        import time
        import urllib.parse

        settings = get_settings()
        attempts = max(1, settings.max_retries) + 1
        delay = settings.rate_delays.get("fred", 0.2)
        key = self._api_key()
        last_err = "unknown"
        for attempt in range(attempts):
            if attempt:
                time.sleep(settings.retry_delay_seconds * (2 ** (attempt - 1)))
            try:
                if key:
                    q = urllib.parse.urlencode(
                        {"series_id": series_id, "api_key": key, "file_type": "json"}
                    )
                    payload = json.loads(self._get(f"{self.API_URL}?{q}"))
                    rows = [
                        (o["date"], o["value"]) for o in payload.get("observations", [])
                    ]
                else:
                    content = self._get(f"{self.BASE_URL}?id={series_id}")
                    if content.lstrip().startswith("<"):
                        last_err = f"HTML error page for {series_id} (throttled?)"
                        continue
                    reader = csv.reader(StringIO(content))
                    next(reader, None)  # Skip header
                    rows = [(r[0], r[1]) for r in reader if len(r) >= 2]
                time.sleep(delay)
                return [(d, v) for d, v in rows if v not in (".", "")]
            except urllib.error.HTTPError as e:
                # Never include the URL: it may contain the API key.
                last_err = f"HTTP {e.code} for {series_id}"
            except urllib.error.URLError as e:
                last_err = f"Connection error for {series_id}: {e.reason}"
            except (ValueError, KeyError) as e:
                last_err = f"Bad payload for {series_id}: {type(e).__name__}"
        raise FetchError(self.source_name, last_err)

    API_URL = "https://api.stlouisfed.org/fred/series/observations"

    def _api_key(self) -> str | None:
        """FINTEL_FRED_KEY from config/env (never logged)."""
        try:
            return get_settings().config.api_keys.fred or None
        except Exception:
            return None

    def _get(self, url: str) -> str:
        settings = get_settings()
        req = urllib.request.Request(url, headers={"User-Agent": settings.user_agent})
        with urllib.request.urlopen(req, timeout=settings.request_timeout) as resp:
            return resp.read().decode("utf-8")

    def get_history(self, series_id: str) -> list[tuple[datetime, float]]:
        """Full history of one series as (date, value), oldest first."""
        out = []
        for d, v in self._request_csv(series_id):
            try:
                out.append((datetime.strptime(d, "%Y-%m-%d"), float(v)))
            except ValueError:
                continue
        return out

    def _fetch_impl(self, **kwargs) -> list[Observation]:
        """Fetch macro indicators."""
        series_ids = kwargs.get("series", list(MACRO_SERIES.keys()))

        if isinstance(series_ids, str):
            series_ids = [series_ids]

        observations = []

        for series_id in series_ids:
            if series_id not in MACRO_SERIES:
                continue

            name, unit = MACRO_SERIES[series_id]

            try:
                data = self._request_csv(series_id)
            except FetchError:
                continue  # Skip failed series, try others

            if not data:
                continue

            # Get latest value
            date_str, value_str = data[-1]

            try:
                date = datetime.strptime(date_str, "%Y-%m-%d")
                value = float(value_str)
            except (ValueError, TypeError):
                continue

            # For inflation indices, calculate YoY change rate
            yoy_change = None
            display_value = value
            display_unit = unit

            if series_id in INFLATION_INDEX_SERIES:
                yoy_change = _calculate_yoy_change(data)
                if yoy_change is not None:
                    # Use the YoY rate as the primary display value
                    display_value = round(yoy_change, 1)
                    display_unit = "% YoY"

            indicator = MacroIndicator(
                series_id=series_id,
                name=name,
                value=display_value,
                date=date,
                unit=display_unit,
            )

            obs_data = {
                "series_id": indicator.series_id,
                "name": indicator.name,
                "value": indicator.value,
                "unit": indicator.unit,
            }

            # Include raw index value for inflation series
            if series_id in INFLATION_INDEX_SERIES:
                obs_data["index_value"] = value
                obs_data["yoy_change"] = yoy_change

            observations.append(
                Observation(
                    source=self.source_name,
                    timestamp=date,
                    category=Category.MACRO,
                    data=obs_data,
                    ticker=None,
                    reliability=self.reliability,
                )
            )

        if not observations:
            raise FetchError(self.source_name, "No macro data retrieved")

        return observations

    def get_unemployment(self) -> list[Observation]:
        """Get unemployment rate."""
        return self.fetch(series="UNRATE")

    def get_inflation(self) -> list[Observation]:
        """Get CPI inflation data."""
        return self.fetch(series="CPIAUCSL")

    def get_fed_rate(self) -> list[Observation]:
        """Get Federal Funds rate."""
        return self.fetch(series="FEDFUNDS")

    def get_yield_curve(self) -> list[Observation]:
        """Get 10Y-2Y Treasury spread (yield curve)."""
        return self.fetch(series="T10Y2Y")

    def get_all_indicators(self) -> list[Observation]:
        """Get all tracked macro indicators."""
        return self.fetch(series=list(MACRO_SERIES.keys()))
