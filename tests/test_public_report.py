"""Public-report sanitizers: vendor-fed values never reach committed JSON."""

import copy

from orchestration.public_report import public_macro_alarm, public_policy_screen

SCREEN = {
    "rows": [
        {
            "ticker": "AAA",
            "verdict": "PASS",
            "reason": "Yahoo data missing",
            "sector": "Tech",
            "marketCap": 5e9,
            "rankScore": 0.9,
            "rankMetrics": {"fwd_pe": 20, "fcf_yield_%": 3, "maxdd_10y_%": -30, "opm_avg_%": 40},
            "checks": [
                {"code": "D1", "value": "$5B", "source": "Yahoo"},
                {"code": "D2", "value": "11y", "source": "Yahoo"},
                {"code": "D3", "value": "-30%", "source": "Yahoo"},
                {"code": "G1", "value": "+16%", "source": "SEC XBRL"},
                {"code": "G4", "value": "1.2", "source": "Yahoo"},
                {"code": "G6", "value": "7/8", "source": "Yahoo"},
            ],
            "notes": ["revenue tag Revenues", "price from Tiingo"],
            "errors": ["yfinance timeout"],
            "rankNotes": ["fiscal years 2017-2025"],
            "context": {"source": "Finnhub (SEC Form 4 transactions)", "insiderBuys90d": 0},
        }
    ],
    "error": "Yahoo screener failed",
}


def test_policy_screen_nulls_live_values_and_drops_vendor_fields():
    row = public_policy_screen(SCREEN)["rows"][0]
    by = {c["code"]: c for c in row["checks"]}
    for code in ("D1", "D2", "D3", "G4", "G6"):
        assert by[code]["value"] is None and by[code]["source"] == "live (local sidecar)"
    assert by["G1"]["value"] == "+16%" and by["G1"]["source"] == "SEC XBRL"
    for k in ("sector", "marketCap", "rankScore"):
        assert k not in row
    assert row["rankMetrics"] == {"opm_avg_%": 40}
    assert row["notes"] == ["revenue tag Revenues"] and row["errors"] == []
    assert row["rankNotes"] == ["fiscal years 2017-2025"]
    assert row["reason"] == "verdict PASS; see checks"
    assert row["context"]["source"] == "SEC Form 4"


def test_policy_screen_error_string_and_input_untouched():
    before = copy.deepcopy(SCREEN)
    out = public_policy_screen(SCREEN)
    assert out["error"] == "policy screen failed; see CI log"
    assert SCREEN == before


def test_policy_screen_keeps_neutral_reason():
    s = {"rows": [{"ticker": "X", "verdict": "FAIL", "reason": "fails G1", "checks": []}]}
    assert public_policy_screen(s)["rows"][0]["reason"] == "fails G1"


def test_macro_alarm_blanks_market_signal_only():
    alarm = {
        "status": "ok",
        "signals": [
            {"key": "market", "value": -12.3, "note": "VTI -12.3%"},
            {"key": "credit", "value": 4.1, "note": "spread"},
        ],
        "errors": ["Yahoo failed", "FRED down"],
    }
    out = public_macro_alarm(alarm)
    market, credit = out["signals"]
    assert market["value"] is None and "live" in market["note"]
    assert credit["value"] == 4.1
    assert out["errors"] == ["FRED down"]
    assert alarm["signals"][0]["value"] == -12.3
