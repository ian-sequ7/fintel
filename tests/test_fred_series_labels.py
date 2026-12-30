"""Each FRED series id must match its label (audit F4/U9: 'Household Debt' was the NYSE
Composite index level, BOGZ1FL073164003Q). Expected values checked on fred.stlouisfed.org."""

from adapters.fred import MACRO_SERIES
from orchestration.macro_fetch import PCT_CHANGE_SERIES

# id -> (label, unit) as published on FRED (title / units), Dec 2026
PINNED = {
    "CMDEBT": ("Household Debt", "Millions USD"),  # Households and Nonprofit Orgs; Debt Securities and Loans; Liability, Level
    "T10Y3M": ("10Y-3M Treasury Spread", "%"),
    "BAMLH0A0HYM2": ("High Yield Spread", "%"),
    "BOPGSTB": ("Trade Balance", "Millions USD"),
}


def test_pinned_series_labels():
    for sid, want in PINNED.items():
        assert MACRO_SERIES[sid] == want, sid


def test_nyse_composite_not_labelled_household_debt():
    assert "BOGZ1FL073164003Q" not in MACRO_SERIES
    assert "BOGZ1FL073164003Q" not in PCT_CHANGE_SERIES
