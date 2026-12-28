"""FRED macro indicators and headwind risks (the only part of the old pipeline still published)."""

from adapters import FredAdapter
from domain import Impact, MacroIndicator, Trend, identify_headwinds
from domain.analysis_types import Risk

MAX_MACRO_INDICATORS = 20
MAX_RISKS = 10

_IMPACT_BANDS = {  # series_id: (below is positive, above is negative)
    "UNRATE": (4.0, 5.5),
    "FEDFUNDS": (3.0, 5.0),
    "T10Y2Y": (0.0, 0.0),
}


def _assess_impact(series_id: str, value: float) -> Impact:
    bands = _IMPACT_BANDS.get(series_id)
    if bands is None:
        return Impact.NEUTRAL
    low, high = bands
    if value < low:
        return Impact.POSITIVE
    if value > high:
        return Impact.NEGATIVE
    return Impact.NEUTRAL


def fetch_macro() -> tuple[list[MacroIndicator], list[Risk]]:
    """Fetch FRED indicators and derive headwinds. Raises on FRED failure."""
    indicators = []
    for obs in FredAdapter().get_all_indicators():
        series_id = obs.data.get("series_id", "")
        value = obs.data.get("value", 0)
        indicators.append(
            MacroIndicator(
                name=obs.data.get("name", series_id),
                series_id=series_id,
                current_value=value,
                unit=obs.data.get("unit", ""),
                trend=Trend.STABLE,
                impact_assessment=_assess_impact(series_id, value),
            )
        )
    risks = identify_headwinds(indicators)
    return indicators[:MAX_MACRO_INDICATORS], risks[:MAX_RISKS]
