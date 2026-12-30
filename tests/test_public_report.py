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


# --- CR-3 / CR-8: failed runs never overwrite the last good data -------------------------------

from orchestration.public_report import guard_degraded, guard_failed_screen, keep_previous_sections  # noqa: E402


def _prev_screen():
    return {
        "generatedAt": "2026-12-29T21:00:00+00:00",
        "counts": {"PASS": 1, "INCOMPLETE": 0, "FAIL": 1},
        "rows": [{"ticker": "AAA", "verdict": "PASS", "checks": []}, {"ticker": "BBB", "verdict": "FAIL", "checks": []}],
    }


def test_errored_screen_keeps_previous_rows_marked_stale():
    out = guard_failed_screen(public_policy_screen({"error": "boom", "counts": {}, "rows": []}), _prev_screen())
    assert len(out["rows"]) == 2 and out["counts"]["PASS"] == 1
    assert all(r["stale"] and r["staleSince"] == "2026-12-29T21:00:00+00:00" for r in out["rows"])
    assert out["error"] == "boom" and out["health"]["failed"] is True
    assert out["generatedAt"] == "2026-12-29T21:00:00+00:00"


def test_good_screen_passes_through_failed_guard():
    good = {"generatedAt": "x", "counts": {"PASS": 1}, "rows": [{"ticker": "C", "verdict": "PASS", "checks": []}]}
    assert guard_failed_screen(good, _prev_screen()) is good


def test_sec_outage_marks_screen_degraded_and_keeps_previous():
    src = "UNVERIFIED: SEC request failed after 4 tries: URLError"
    rows = [
        {"ticker": t, "verdict": "INCOMPLETE", "checks": [{"code": "G1", "result": "UNKNOWN", "source": src}], "errors": []}
        for t in ("AAA", "BBB")
    ]
    pub = public_policy_screen({"health": {"degraded": False}, "rows": rows})
    assert pub["health"]["degraded"] is True and pub["health"]["secFailures"] == 2
    out = guard_degraded(pub, _prev_screen())
    assert [r["verdict"] for r in out["rows"]] == ["PASS", "FAIL"] and all(r.get("stale") for r in out["rows"])


def test_failed_macro_and_smart_money_carry_previous_forward():
    prev = {
        "macro": {
            "indicators": [{"id": "T10Y3M"}],
            "lastUpdated": "2026-12-29T21:00:00+00:00",
            "ruleC": {"signals": [{"key": "curve"}], "generatedAt": "2026-12-29T21:00:01+00:00"},
        },
        "smartMoneyV2": {"funds": [{"name": "F"}], "byTicker": {"A": {}}, "generatedAt": "2026-12-29T21:05:00+00:00"},
    }
    now = {
        "macro": {"indicators": [], "lastUpdated": "2026-12-30T21:00:00+00:00", "ruleC": {"signals": [], "errors": ["FRED down"]}},
        "smartMoneyV2": {"funds": [], "byTicker": {}, "errors": ["13F failed"]},
    }
    out = keep_previous_sections(now, prev)
    assert out["macro"]["indicators"] == [{"id": "T10Y3M"}] and out["macro"]["stale"] is True
    assert out["macro"]["lastUpdated"] == "2026-12-29T21:00:00+00:00"
    rc = out["macro"]["ruleC"]
    assert rc["carriedForward"] is True and rc["staleSince"] == "2026-12-29T21:00:01+00:00"
    assert rc["errors"] == ["FRED down"]
    assert out["smartMoneyV2"]["funds"] == [{"name": "F"}] and out["smartMoneyV2"]["errors"] == ["13F failed"]
    assert out["smartMoneyV2"]["staleSince"] == "2026-12-29T21:05:00+00:00"


def test_good_sections_not_replaced():
    now = {"macro": {"indicators": [{"id": "X"}], "ruleC": {"signals": [{"key": "c"}]}}, "smartMoneyV2": {"funds": [{"n": 1}]}}
    out = keep_previous_sections(now, {"macro": {"indicators": [{"id": "OLD"}]}, "smartMoneyV2": {"funds": [{"n": 0}]}})
    assert out["macro"]["indicators"] == [{"id": "X"}] and "stale" not in out["macro"]


def test_g4_caveat_survives_sanitizing_and_pass_reason_says_partial():
    from domain.policy_screen import G4_CAVEAT

    pub = public_policy_screen(
        {"rows": [{"ticker": "M", "verdict": "PASS", "reason": "x", "checks": [
            {"code": "G4", "result": "PASS", "value": "PEG 0.91 ...; vs own 5-yr average NOT CHECKED", "source": "Yahoo"}]}]}
    )
    g4 = pub["rows"][0]["checks"][0]
    assert g4["value"] is None and "5-yr average" in g4["caveat"] and "yahoo" not in g4["caveat"].lower()
    assert "5-yr average not checked" in G4_CAVEAT
