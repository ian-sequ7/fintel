"""Smart Money v2: fixture XML/JSON only, no network."""

import json

import pytest

from adapters import openfigi, sec_13f_v2 as v, sec_nport
from orchestration import smart_money_v2 as sm

NS = "http://www.sec.gov/edgar/document/thirteenf/informationtable"


def _row(name, cusip, value, shares, unit="SH", put_call=None):
    pc = f"<putCall>{put_call}</putCall>" if put_call else ""
    return (
        f"<infoTable><nameOfIssuer>{name}</nameOfIssuer><titleOfClass>COM</titleOfClass>"
        f"<cusip>{cusip}</cusip><value>{value}</value>"
        f"<shrsOrPrnAmt><sshPrnamt>{shares}</sshPrnamt><sshPrnamtType>{unit}</sshPrnamtType></shrsOrPrnAmt>"
        f"{pc}<investmentDiscretion>DFND</investmentDiscretion></infoTable>"
    )


def _table(*rows):
    return f'<informationTable xmlns="{NS}">{"".join(rows)}</informationTable>'


INFOTABLE = _table(
    _row("APPLE INC", "037833100", 1000, 10),
    _row("APPLE INC", "037833100", 500, 5),  # second manager line, same CUSIP
    _row("APPLE INC", "037833100", 9999, 99, put_call="Put"),  # option, excluded
    _row("SOME BOND", "111111AA1", 5000, 5000, unit="PRN"),  # principal, excluded
    _row("CISCO SYSTEMS INC", "17275R102", 200, 4),
)


def H(shares, value, name="X"):
    return v.Holding(name, shares, value)


# --- parsing ---------------------------------------------------------------


def test_parse_infotable_reads_all_rows_and_flags():
    rows = v.parse_infotable(INFOTABLE)
    assert len(rows) == 5
    assert {r.put_call for r in rows} == {None, "PUT"}
    assert {r.unit for r in rows} == {"SH", "PRN"}


def test_aggregate_sums_cusip_and_excludes_options_and_prn():
    out = v.aggregate(v.parse_infotable(INFOTABLE), "2026-09-30")
    assert set(out) == {"037833100", "17275R102"}
    assert out["037833100"].shares == 15
    assert out["037833100"].value == 1500


def test_value_units_before_and_after_2023():
    rows = v.parse_infotable(_table(_row("A", "000000001", 7, 1)))
    assert v.aggregate(rows, "2022-12-31")["000000001"].value == 7000  # thousands
    assert v.aggregate(rows, "2023-03-31")["000000001"].value == 7  # dollars
    assert v.value_multiplier("2023-01-01") == 1


def test_fix_units_scales_filer_that_still_reports_thousands():
    # $250/share stock reported in thousands after 2023: implied price 0.25
    h = {f"C{i}": H(1000, 250.0) for i in range(5)}
    fixed, note = v.fix_units(h)
    assert fixed["C0"].value == 250_000.0
    assert "x1000" in note


def test_fix_units_leaves_plausible_and_flags_unfixable():
    ok = {"A": H(10, 1000.0)}  # $100/share
    assert v.fix_units(ok) == (ok, None)
    weird = {"A": H(10, 1e12)}
    out, note = v.fix_units(weird)
    assert out is weird and "unverified" in note


# --- amendments -------------------------------------------------------------


def _ref(acc, form, filed):
    return v.FilingRef(acc, form, filed, "2026-09-30")


def _rows(*pairs):
    return [v.InfoRow(c, c, s, 1.0, None, "SH") for c, s in pairs]


def test_restatement_replaces_original():
    rows, warn = v.apply_amendments(
        [
            (_ref("1", "13F-HR", "2026-11-01"), None, _rows(("A", 10))),
            (_ref("2", "13F-HR/A", "2026-11-20"), "RESTATEMENT", _rows(("B", 5))),
        ]
    )
    assert [r.cusip for r in rows] == ["B"] and not warn


def test_new_holdings_amendment_adds_to_original():
    rows, _ = v.apply_amendments(
        [
            (_ref("2", "13F-HR/A", "2026-11-20"), "NEW HOLDINGS", _rows(("B", 5))),
            (_ref("1", "13F-HR", "2026-11-01"), None, _rows(("A", 10))),
        ]
    )
    assert sorted(r.cusip for r in rows) == ["A", "B"]


def test_unknown_amendment_type_is_ignored_with_warning():
    rows, warn = v.apply_amendments(
        [
            (_ref("1", "13F-HR", "2026-11-01"), None, _rows(("A", 10))),
            (_ref("2", "13F-HR/A", "2026-11-20"), None, _rows(("B", 5))),
        ]
    )
    assert [r.cusip for r in rows] == ["A"] and warn


def test_parse_amendment_type():
    xml = "<edgarSubmission><formData><coverPage><amendmentInfo><amendmentType>New Holdings</amendmentType></amendmentInfo></coverPage></formData></edgarSubmission>"
    assert v.parse_amendment_type(xml) == "NEW HOLDINGS"


def test_select_periods_and_infotable_name():
    sub = {
        "filings": {
            "recent": {
                "accessionNumber": ["a1", "a2", "a3", "a4", "a5"],
                "form": ["13F-HR", "13F-HR/A", "13F-HR", "10-K", "13F-HR"],
                "filingDate": ["2026-11-16", "2026-11-20", "2026-08-14", "2026-02-01", "2026-05-15"],
                "reportDate": ["2026-09-30", "2026-09-30", "2026-06-30", "2025-12-31", "2026-03-31"],
            }
        }
    }
    periods = v.select_periods(v.parse_submissions(sub), 2)
    assert [p for p, _ in periods] == ["2026-09-30", "2026-06-30"]
    assert [r.accession for r in periods[0][1]] == ["a1", "a2"]
    index = {
        "directory": {
            "item": [
                {"name": "primary_doc.xml", "size": "5553"},
                {"name": "60471.xml", "size": "44737"},
                {"name": "x-index.html", "size": ""},
            ]
        }
    }
    assert v.find_infotable_name(index) == "60471.xml"


# --- diff -------------------------------------------------------------------


def _by_key(changes):
    return {c.key: c for c in changes}


def test_every_change_type():
    prev = {
        "ADD": H(100, 1000),
        "TRIM": H(100, 1000),
        "SAME": H(100, 1000),
        "NOISE": H(100, 1000),
        "GONE": H(50, 500),
    }
    cur = {
        "ADD": H(120, 1500),
        "TRIM": H(80, 700),
        "SAME": H(100, 1100),
        "NOISE": H(104, 1200),  # +4% is inside the 5% band
        "FRESH": H(10, 100),
    }
    c = _by_key(v.diff_holdings(cur, prev))
    assert c["ADD"].change == "ADDED" and c["ADD"].change_pct == 20.0
    assert c["TRIM"].change == "TRIMMED" and c["TRIM"].change_pct == -20.0
    assert c["SAME"].change == "UNCHANGED"
    assert c["NOISE"].change == "UNCHANGED"
    assert c["FRESH"].change == "NEW" and c["FRESH"].shares_prev is None
    assert c["GONE"].change == "SOLD_OUT" and c["GONE"].shares == 0 and c["GONE"].shares_prev == 50


def test_split_heuristic_marks_unchanged_with_note():
    # 2-for-1: shares double, price halves, value flat
    c = _by_key(v.diff_holdings({"S": H(200, 1000)}, {"S": H(100, 1000)}))["S"]
    assert c.change == "UNCHANGED" and "split" in c.note
    # genuine add with the price rising too is not a split
    c = _by_key(v.diff_holdings({"S": H(200, 2400)}, {"S": H(100, 1000)}))["S"]
    assert c.change == "ADDED" and c.note is None


def test_no_prior_quarter_is_not_reported_as_new():
    c = v.diff_holdings({"A": H(1, 1)}, None)
    assert c[0].change == "UNCHANGED" and c[0].shares_prev is None


def test_stale_detection():
    assert v.is_stale("2026-03-31", "2026-09-30")  # two quarters behind
    assert not v.is_stale("2026-06-30", "2026-09-30")  # one quarter behind
    assert not v.is_stale("2026-09-30", "2026-09-30")
    assert v.is_stale("2025-09-30", "2026-09-30")


# --- OpenFIGI ---------------------------------------------------------------

FIGI_RESPONSE = [
    {"data": [{"ticker": "AAPL", "exchCode": "US", "marketSector": "Equity", "securityType": "Common Stock"}]},
    {"data": [{"ticker": "CSCO", "exchCode": "US", "marketSector": "Equity", "securityType": "Common Stock"}]},
    {"warning": "No identifier found."},
    {"error": "Invalid idValue format."},
]


def test_parse_mapping_response():
    out = openfigi.parse_mapping_response(["037833100", "17275R102", "ZZZ", "BAD"], FIGI_RESPONSE)
    assert out == {"037833100": "AAPL", "17275R102": "CSCO", "ZZZ": None, "BAD": None}


def test_pick_ticker_prefers_us_common_stock_and_normalizes_share_class():
    data = [
        {"ticker": "XYZ", "exchCode": "LN", "marketSector": "Equity", "securityType": "Common Stock"},
        {"ticker": "ABC", "exchCode": "US", "marketSector": "Equity", "securityType": "ETP"},
        {"ticker": "BRK/B", "exchCode": "US", "marketSector": "Equity", "securityType": "Common Stock"},
        {"ticker": "DEF", "exchCode": "US", "marketSector": "Corp", "securityType": "Common Stock"},
    ]
    assert openfigi.pick_ticker(data) == "BRK-B"
    assert openfigi.pick_ticker([data[0]]) is None


def test_normalize_name_and_name_index():
    assert openfigi.normalize_name("Apple Inc.") == openfigi.normalize_name("APPLE INC")
    assert openfigi.normalize_name("Foo Corp Class A") == "FOO"
    index = openfigi.build_name_index(
        {
            "0": {"title": "Apple Inc.", "ticker": "AAPL"},
            "1": {"title": "Alphabet Inc.", "ticker": "GOOGL"},
            "2": {"title": "ALPHABET INC", "ticker": "GOOG"},
        }
    )
    assert index["APPLE"] == "AAPL"
    assert index["ALPHABET"] is None  # ambiguous: never guessed


def _no_sleep(_):
    pass


def test_resolve_uses_cache_then_name_fallback_and_never_guesses(tmp_path):
    cache = tmp_path / "c.json"
    cache.write_text(json.dumps({"037833100": "AAPL"}))
    calls = []

    def post(jobs):
        calls.append(jobs)
        return [{"warning": "No identifier found."} for _ in jobs], {}

    res = openfigi.resolve(
        {"037833100": "APPLE INC", "111111111": "ACME HOLDINGS INC", "222222222": "UNKNOWN CO"},
        cache_path=cache,
        post=post,
        name_index={"ACME HOLDINGS": "ACME"},
        sleep=_no_sleep,
    )
    assert res.mapping == {"037833100": "AAPL", "111111111": "ACME", "222222222": None}
    assert res.api_calls == 1 and len(calls[0]) == 2  # cached CUSIP not requested
    assert res.name_matches == 1
    # misses are cached, so a warm run makes no calls
    res2 = openfigi.resolve(
        {"111111111": "ACME HOLDINGS INC"}, cache_path=cache, post=post, name_index={}, sleep=_no_sleep
    )
    assert res2.api_calls == 0


def test_resolve_batches_of_ten_and_does_not_cache_failures(tmp_path):
    cache = tmp_path / "c.json"
    cusips = {f"{i:09d}": "N" for i in range(23)}
    seen = []

    def post(jobs):
        seen.append(len(jobs))
        return [{"data": [{"ticker": "T", "exchCode": "US", "marketSector": "Equity"}]} for _ in jobs], {}

    openfigi.resolve(cusips, cache_path=cache, post=post, name_index={}, sleep=_no_sleep)
    assert seen == [10, 10, 3]

    def boom(jobs):
        raise openfigi.FigiError("OpenFIGI HTTP 500")

    c2 = tmp_path / "c2.json"
    res = openfigi.resolve({"333333333": "X"}, cache_path=c2, post=boom, name_index={}, sleep=_no_sleep)
    assert res.mapping["333333333"] is None and res.errors and not c2.exists()


def test_resolve_waits_and_retries_on_rate_limit(tmp_path):
    waits, state = [], {"n": 0}

    def post(jobs):
        state["n"] += 1
        if state["n"] == 1:
            raise openfigi._RateLimited(42.0)
        return [{"data": [{"ticker": "T", "exchCode": "US", "marketSector": "Equity"}]}], {}

    res = openfigi.resolve(
        {"444444444": "X"}, cache_path=tmp_path / "c.json", post=post, name_index={}, sleep=waits.append
    )
    assert waits == [42.0] and res.mapping["444444444"] == "T"


# --- N-PORT -----------------------------------------------------------------


def _nport(series_id, name, rep_date="2026-09-30"):
    return f"""<edgarSubmission xmlns="http://www.sec.gov/edgar/nport" xmlns:com="c">
<headerData><filerInfo><seriesClassInfo><seriesId>{series_id}</seriesId></seriesClassInfo></filerInfo></headerData>
<formData><genInfo><seriesName>{name}</seriesName><seriesId>{series_id}</seriesId><repPdDate>{rep_date}</repPdDate></genInfo>
<invstOrSecs>
<invstOrSec><name>Abbott Laboratories</name><cusip>002824100</cusip><identifiers><ticker value="ABT"/></identifiers><pctVal>0.72</pctVal></invstOrSec>
<invstOrSec><name>No Ticker Co</name><cusip>999999999</cusip><identifiers><isin value="US9999999999"/></identifiers><pctVal>0.3</pctVal></invstOrSec>
</invstOrSecs></formData></edgarSubmission>"""


def test_parse_nport_fields():
    r = sec_nport.parse_nport(_nport("S000088363", "Dem ETF"), "2026-11-25")
    assert (r.series_id, r.as_of, r.filed) == ("S000088363", "2026-09-30", "2026-11-25")
    assert [(h.name, h.ticker, h.cusip, h.pct) for h in r.holdings] == [
        ("Abbott Laboratories", "ABT", "002824100", 0.72),
        ("No Ticker Co", None, "999999999", 0.3),
    ]


def test_nport_series_filtering(monkeypatch):
    sub = {
        "filings": {
            "recent": {
                "form": ["NPORT-P", "NPORT-P", "NPORT-P", "10-K"],
                "filingDate": ["2026-11-25", "2026-11-25", "2026-08-25", "2026-11-26"],
                "accessionNumber": ["0001-26-1", "0001-26-2", "0001-26-3", "0001-26-4"],
            }
        }
    }
    docs = {
        "000126" + "1": _nport("S000000001", "Other"),
        "000126" + "2": _nport("S000088363", "Wanted"),
        "000126" + "3": _nport("S000088363", "Wanted older", "2026-06-30"),
    }

    def fake_text(url, max_bytes=None):
        key = url.split("/")[-2]
        text = docs[key.replace("0001", "0001")[: len(key)]] if key in docs else None
        assert text is not None, url
        return text[:max_bytes] if max_bytes else text

    monkeypatch.setattr(sec_nport.sec_facts, "_get_json", lambda url: sub)
    monkeypatch.setattr(sec_nport.sec_facts, "get_text", fake_text)
    r = sec_nport.fetch_latest(1742912, "S000088363")
    assert r.series_name == "Wanted" and r.filed == "2026-11-25"
    assert sec_nport.fetch_latest(1742912, "S999999999") is None


# --- Orchestrator contract ----------------------------------------------------

FUND_KEYS = {"cik", "name", "manager", "period", "filed", "prevPeriod", "stale", "top10WeightPct", "positions"}
POS_KEYS = {"ticker", "name", "shares", "value", "weightPct", "change", "sharesPrev", "changePct", "note"}


def _snap(period, **cusips):
    return v.Snapshot(period, "2026-11-16", {c: H(*args, name=c) for c, args in cusips.items()})


def test_build_smart_money_v2_matches_contract(monkeypatch):
    cfg = {
        "funds": [
            {"cik": 1, "name": "Fresh", "manager": "M1"},
            {"cik": 2, "name": "Old", "manager": "M2"},
        ],
        "congress": {"nanc": {"cik": 9, "series_id": "S1"}, "kruz": {"ticker": "KRUZ"}},
    }
    snaps = {
        1: [
            _snap("2026-09-30", AAA=(120, 1200.0), BBB=(10, 100.0), ZZZ=(5, 50.0)),
            _snap("2026-06-30", AAA=(100, 1000.0), CCC=(7, 70.0)),
        ],
        2: [_snap("2026-03-31", AAA=(1, 10.0)), _snap("2025-12-31", AAA=(1, 10.0))],
    }
    monkeypatch.setattr(sm, "_load_config", lambda: cfg)
    monkeypatch.setattr(sm.sec_13f_v2, "fetch_snapshots", lambda cik: snaps[cik])
    tick = {"AAA": "AAA", "BBB": "BBB", "CCC": "CCC", "ZZZ": None}
    monkeypatch.setattr(
        sm.openfigi, "resolve", lambda need, **k: openfigi.ResolveResult(mapping={c: tick.get(c) for c in need})
    )
    monkeypatch.setattr(
        sm.sec_nport,
        "fetch_latest",
        lambda cik, sid: sec_nport.parse_nport(_nport("S1", "N"), "2026-11-25"),
    )
    monkeypatch.setattr(sm.sec_nport, "find_series_by_symbol", lambda s: None)

    out = sm.build_smart_money_v2()
    assert set(out) == {"generatedAt", "latestPeriod", "coverage", "funds", "byTicker", "congress", "errors", "warnings"}
    assert out["generatedAt"].endswith("+00:00")
    assert out["latestPeriod"] == "2026-09-30"
    assert set(out["coverage"]) == {"mappedValuePct", "unmappedRows"}
    assert out["coverage"]["unmappedRows"] == 1
    fresh, old = out["funds"]
    assert set(fresh) == FUND_KEYS and all(set(p) == POS_KEYS for p in fresh["positions"])
    assert fresh["prevPeriod"] == "2026-06-30" and not fresh["stale"] and old["stale"]
    by = {p["ticker"]: p for p in fresh["positions"]}
    assert set(by) == {"AAA", "BBB", "CCC"}  # unmapped ZZZ hidden, sold-out CCC kept
    assert by["AAA"]["change"] == "ADDED" and by["BBB"]["change"] == "NEW"
    assert by["CCC"]["change"] == "SOLD_OUT" and by["CCC"]["shares"] == 0
    # weight uses the fund's full value, so hidden unmapped rows are not redistributed
    assert by["AAA"]["weightPct"] == pytest.approx(1200 / 1350 * 100, abs=0.01)
    # stale fund excluded from byTicker
    assert out["byTicker"]["AAA"] == {
        "holders": ["Fresh"], "added": ["Fresh"], "trimmed": [], "new": [], "soldOut": [],
    }  # fmt: skip
    assert out["byTicker"]["CCC"]["soldOut"] == ["Fresh"] and out["byTicker"]["CCC"]["holders"] == []
    c = out["congress"]
    assert set(c) == {"nanc", "kruz", "note"} and c["kruz"] is None and "KRUZ" in c["note"]
    assert set(c["nanc"]) == {"asOf", "filed", "holdings"}
    assert {"ticker", "name", "weightPct"} == set(c["nanc"]["holdings"][0])
    assert out["errors"] == []


def test_build_never_raises_and_reports_errors(monkeypatch):
    def boom():
        raise RuntimeError("config broke")

    monkeypatch.setattr(sm, "_load_config", boom)
    out = sm.build_smart_money_v2()
    assert out["funds"] == [] and out["errors"] and "config broke" in out["errors"][0]
    assert set(out) == {"generatedAt", "latestPeriod", "coverage", "funds", "byTicker", "congress", "errors", "warnings"}


def test_one_failing_fund_does_not_drop_others(monkeypatch):
    cfg = {"funds": [{"cik": 1, "name": "Bad", "manager": "m"}, {"cik": 2, "name": "Good", "manager": "m"}]}

    def fetch(cik):
        if cik == 1:
            raise sm.sec_13f_v2.sec_facts.SecError("SEC 404")
        return [_snap("2026-09-30", AAA=(1, 10.0))]

    monkeypatch.setattr(sm, "_load_config", lambda: cfg)
    monkeypatch.setattr(sm.sec_13f_v2, "fetch_snapshots", fetch)
    monkeypatch.setattr(
        sm.openfigi, "resolve", lambda need, **k: openfigi.ResolveResult(mapping={c: c for c in need})
    )
    out = sm.build_smart_money_v2()
    assert [f["name"] for f in out["funds"]] == ["Good"]
    assert any("Bad" in e for e in out["errors"])
    assert out["congress"]["nanc"] is None
