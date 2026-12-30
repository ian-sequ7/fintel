"""Phase B SEC data: Form 4, 13F data set, statements, shard writer, insider context. Fixtures only."""

from __future__ import annotations

import datetime as dt
import io
import json
import zipfile
from pathlib import Path

import pytest

from adapters import sec_13f_dataset as ds
from adapters import sec_facts, sec_form4
from orchestration import insider_context, sec_shards

# --------------------------------------------------------------------------- Form 4

FORM4_XML = """<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0508</schemaVersion>
  <documentType>4</documentType>
  <periodOfReport>2026-12-10</periodOfReport>
  <aff10b5One>{flag}</aff10b5One>
  <issuer><issuerCik>0000320193</issuerCik><issuerTradingSymbol>AAPL</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>1</rptOwnerCik><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>Chief Financial Officer</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-12-10</value></transactionDate>
      <transactionCoding><transactionFormType>4</transactionFormType><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1,000</value></transactionShares>
        <transactionPricePerShare><value>250.5</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-11</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>10</value></transactionShares>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <derivativeTable>
    <derivativeTransaction>
      <transactionDate><value>2026-12-10</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
    </derivativeTransaction>
  </derivativeTable>
</ownershipDocument>
"""


def test_parse_form4_rows_and_10b5_flag():
    rows = sec_form4.parse_form4(FORM4_XML.format(flag="1"), "0000320193-26-000001")
    assert len(rows) == 2  # derivative table ignored
    s, p = rows
    assert s["transaction_code"] == "S" and s["shares_change"] == 1000
    assert s["transaction_price"] == 250.5 and s["transaction_date"] == "2026-12-10"
    assert s["name"] == "DOE JANE" and s["title"] == "Chief Financial Officer"
    assert s["accession"] == "0000320193-26-000001" and s["is10b5_1"] is True
    assert s["shares_after"] == 5000 and s["acquired_disposed"] == "D"
    assert p["transaction_price"] is None  # missing price stays None


def test_parse_form4_flag_off_or_absent():
    assert not sec_form4.parse_form4(FORM4_XML.format(flag="0"), "a")[0]["is10b5_1"]
    no_flag = FORM4_XML.format(flag="1").replace("<aff10b5One>1</aff10b5One>", "")
    assert not sec_form4.parse_form4(no_flag, "a")[0]["is10b5_1"]


def test_parse_form4_director_title_fallback():
    xml = FORM4_XML.format(flag="0").replace("<officerTitle>Chief Financial Officer</officerTitle>", "")
    assert sec_form4.parse_form4(xml, "a")[0]["title"] == "Director"


def test_list_form4_filters_form_and_window_and_raw_url():
    sub = {
        "filings": {
            "recent": {
                "accessionNumber": ["a-1", "a-2", "a-3", "a-4"],
                "form": ["4", "4/A", "10-Q", "4"],
                "filingDate": ["2026-12-20", "2026-12-21", "2026-12-22", "2026-01-01"],
                "primaryDocument": ["xslF345X06/form4.xml", "x.xml", "q.htm", "xslF345X06/old.xml"],
            }
        }
    }
    refs = sec_form4.list_form4(sub, dt.date(2026, 11, 1))
    assert [r.accession for r in refs] == ["a-1"]
    url = sec_form4.raw_xml_url(320193, refs[0])
    assert url.endswith("/320193/a1/form4.xml")  # xsl prefix dropped, dashes removed


# --------------------------------------------------------------------------- 13F data set

SUBMISSION = (
    "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\tPERIODOFREPORT\n"
    "A1\t10-NOV-2026\t13F-HR\t100\t30-SEP-2026\n"
    "A2\t12-NOV-2026\t13F-HR\t200\t30-SEP-2026\n"
    "A2R\t20-NOV-2026\t13F-HR/A\t200\t30-SEP-2026\n"
    "A3\t13-NOV-2026\t13F-HR\t300\t30-SEP-2026\n"
    "A3N\t25-NOV-2026\t13F-HR/A\t300\t30-SEP-2026\n"
    "OLD\t01-SEP-2026\t13F-HR\t100\t30-JUN-2026\n"
    "NT\t01-SEP-2026\t13F-NT\t400\t30-SEP-2026\n"
)
COVER = (
    "ACCESSION_NUMBER\tISAMENDMENT\tAMENDMENTTYPE\tFILINGMANAGER_NAME\n"
    "A1\tN\t\tVANGUARD GROUP INC\n"
    "A2\tN\t\tBLACKROCK INC\n"
    "A2R\tY\tRESTATEMENT\tBLACKROCK INC\n"
    "A3\tN\t\tSMALL FUND LP\n"
    "A3N\tY\tNEW HOLDINGS\tSMALL FUND LP\n"
    "OLD\tN\t\tVANGUARD GROUP INC\n"
)
_H = "ACCESSION_NUMBER\tNAMEOFISSUER\tCUSIP\tVALUE\tSSHPRNAMT\tSSHPRNAMTTYPE\tPUTCALL\n"
INFO = (
    _H
    + "A1\tAPPLE INC\t037833100\t1000\t10\tSH\t\n"
    + "A1\tAPPLE INC\t037833100\t500\t5\tSH\t\n"  # same CUSIP summed
    + "A1\tAPPLE INC\t037833100\t9999\t99\tSH\tCall\n"  # option dropped
    + "A1\tAPPLE INC\t037833100\t7777\t77\tPRN\t\n"  # PRN dropped
    + "A1\tOTHER CO\t999999999\t1\t1\tSH\t\n"  # not in universe
    + "A2\tAPPLE INC\t037833100\t2000\t20\tSH\t\n"  # restated away
    + "A2R\tAPPLE INC\t037833100\t3000\t30\tSH\t\n"
    + "A3\tAPPLE INC\t037833100\t100\t1\tSH\t\n"
    + "A3N\tMICROSOFT CORP\t594918104\t400\t4\tSH\t\n"  # NEW HOLDINGS adds
    + "OLD\tAPPLE INC\t037833100\t5\t5\tSH\t\n"  # older period ignored
)


def _zip(tmp_path: Path) -> Path:
    p = tmp_path / "01sep2026-30nov2026_form13f.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("SUBMISSION.tsv", SUBMISSION)
        zf.writestr("COVERPAGE.tsv", COVER)
        zf.writestr("INFOTABLE.tsv", INFO)
    return p


def test_dates_and_zip_link_choice():
    assert ds.parse_date("30-SEP-2026") == "2026-09-30" and ds.parse_date("junk") == ""
    html = (
        '<a href="/files/dera/01jun2026-31aug2026_form13f.zip">x</a>'
        '<a href="/files/dera/01sep2026-30nov2026_form13f.zip">y</a>'
        '<a href="/files/dera/2023q4_form13f.zip">z</a>'
    )
    assert ds.newest_zip_url(html).endswith("/01sep2026-30nov2026_form13f.zip")
    assert ds.newest_zip_url(html).startswith("https://www.sec.gov/")
    with pytest.raises(sec_facts.SecError):
        ds.newest_zip_url("<html></html>")


def test_dataset_parse_amend_filter(tmp_path):
    with zipfile.ZipFile(_zip(tmp_path)) as zf:
        period, subs = ds.read_submissions(zf)
        assert period == "2026-09-30" and "OLD" not in subs and "NT" not in subs
        covers = ds.read_coverpages(zf, set(subs))
        totals, rows, names = ds.read_infotable(zf, set(subs))
    assert totals["037833100"] == 1500 + 2000 + 3000 + 100  # options/PRN excluded
    assert "999999999" in totals  # filtering to the universe happens at ticker mapping
    by_filer = ds.holdings_by_filer(subs, covers, rows, period)
    assert by_filer[100][1]["037833100"].shares == 15
    assert by_filer[200][1]["037833100"].shares == 30  # RESTATEMENT replaced A2
    assert set(by_filer[300][1]) == {"037833100", "594918104"}  # NEW HOLDINGS added
    mapping = {"037833100": "AAPL", "594918104": "MSFT"}
    out = ds.build_holders(by_filer, mapping, {"AAPL"}, top_n=2)
    assert out["AAPL"]["filers"] == 3 and "MSFT" not in out
    assert [r["name"] for r in out["AAPL"]["rows"]] == ["BLACKROCK INC", "VANGUARD GROUP INC"]
    assert out["AAPL"]["rows"][0]["value"] == 3000.0


def test_process_zip_stops_resolving_when_universe_found(tmp_path):
    calls = []

    class Res:
        def __init__(self, mapping):
            self.mapping, self.errors = mapping, []

    def fake_resolve(batch):
        calls.append(sorted(batch))
        return Res({c: {"037833100": "AAPL"}.get(c) for c in batch})

    mapping, errors = ds.resolve_universe_cusips(
        {"037833100": 10, "594918104": 5}, {}, {"AAPL"}, resolve=fake_resolve, chunk=1
    )
    assert len(calls) == 1 and mapping == {"037833100": "AAPL"} and not errors
    result = ds.process_zip(
        _zip(tmp_path), {"AAPL", "MSFT"}, resolve=lambda b: Res({c: {"037833100": "AAPL", "594918104": "MSFT"}.get(c) for c in b})
    )
    assert result["byTicker"]["AAPL"]["filers"] == 3 and result["byTicker"]["MSFT"]["filers"] == 1
    assert result["datasetFile"].endswith("form13f.zip")
    result = ds.process_zip(_zip(tmp_path), set(), resolve=fake_resolve)
    assert result["period"] == "2026-09-30" and result["byTicker"] == {}


# --------------------------------------------------------------------------- statements


def _fact(end, val, start=None, form="10-K", filed="2027-01-01", fy=None):
    r = {"end": end, "val": val, "form": form, "filed": filed}
    if start:
        r["start"] = start
    return r


def _facts():
    rev_old = [_fact("2022-12-31", 400, "2022-01-01", filed="2023-02-01")]  # retired tag
    rev = [
        _fact("2023-12-31", 1000, "2023-01-01", filed="2024-02-01"),
        _fact("2024-12-31", 1200, "2024-01-01", filed="2025-02-01"),
        _fact("2024-03-31", 250, "2024-01-01", "10-Q", "2024-05-01"),
        _fact("2024-06-30", 290, "2024-04-01", "10-Q", "2024-08-01"),
        _fact("2024-09-30", 310, "2024-07-01", "10-Q", "2024-11-01"),
    ]
    return {
        "facts": {
            "us-gaap": {
                "SalesRevenueNet": {"units": {"USD": rev_old}},
                "Revenues": {"units": {"USD": rev}},
                "NetIncomeLoss": {"units": {"USD": [_fact("2024-12-31", 100, "2024-01-01")]}},
                "EarningsPerShareDiluted": {"units": {"USD/shares": [_fact("2024-12-31", 1.23456, "2024-01-01")]}},
                "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [_fact("2024-12-31", 300, "2024-01-01")]}},
                "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [_fact("2024-12-31", 80, "2024-01-01")]}},
                "Assets": {"units": {"USD": [_fact("2024-12-31", 5000), _fact("2024-06-30", 4800, form="10-Q")]}},
            }
        }
    }


def test_statements_annual_quarterly_tags_and_q4():
    st = sec_facts.statements(_facts())
    a, q = st["annual"], st["quarterly"]
    assert a["tags"]["revenue"] == "Revenues"  # newest tag wins, retired tag never mixed in
    assert a["periods"][-1] == "2024-12" and a["lines"]["revenue"][-1] == 1200
    assert "2022-12" not in a["periods"]
    assert a["lines"]["epsDiluted"][-1] == 1.2346
    assert a["lines"]["fcf"][-1] == 220 and a["tags"]["fcf"] == "ocf - capex"
    assert a["lines"]["totalAssets"][-1] == 5000
    # Q4 = FY - (Q1+Q2+Q3) = 1200 - 850
    assert q["periods"][-1] == "2024-12-31" and q["lines"]["revenue"][-1] == 350
    assert q["lines"]["totalAssets"][q["periods"].index("2024-06-30")] == 4800


def test_statements_foreign_filer_is_empty():
    st = sec_facts.statements({"facts": {"ifrs-full": {}}})
    assert st["annual"]["periods"] == [] and st["quarterly"]["lines"] == {}


# --------------------------------------------------------------------------- shards

AS_OF = dt.date(2026, 12, 26)


def _sub(form4=(("0001-26-000001", "2026-12-20"),), tenq="0000-26-000100"):
    accs = [a for a, _ in form4] + [tenq]
    forms = ["4"] * len(form4) + ["10-Q"]
    filed = [d for _, d in form4] + ["2026-11-01"]
    docs = ["xslF345X06/form4.xml"] * len(form4) + ["q.htm"]
    return {
        "filings": {
            "recent": {"accessionNumber": accs, "form": forms, "filingDate": filed, "primaryDocument": docs}
        }
    }


def test_newest_source_filing_and_shares_outstanding():
    sub = _sub()
    sub["filings"]["recent"]["accessionNumber"].append("k")
    sub["filings"]["recent"]["form"].append("10-K")
    sub["filings"]["recent"]["filingDate"].append("2026-12-01")
    sub["filings"]["recent"]["primaryDocument"].append("k.htm")
    assert sec_shards.newest_source_filing(sub) == {"accession": "k", "form": "10-K", "filed": "2026-12-01"}
    facts = {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
        {"end": "2026-01-01", "val": 5, "filed": "a"}, {"end": "2026-10-01", "val": 7, "filed": "b"}]}}}}}
    assert sec_shards.shares_outstanding(facts) == {"value": 7, "asOf": "2026-10-01"}
    assert sec_shards.shares_outstanding({}) is None


def test_insider_summary_values():
    rows = [
        {"transaction_date": "2026-12-01", "transaction_code": "P", "shares_change": 10, "transaction_price": 5.0},
        {"transaction_date": "2026-12-02", "transaction_code": "S", "shares_change": 4, "transaction_price": 10.0},
        {"transaction_date": "2026-12-02", "transaction_code": "F", "shares_change": 4, "transaction_price": 10.0},
        {"transaction_date": "2026-01-02", "transaction_code": "S", "shares_change": 4, "transaction_price": 10.0},
    ]
    s = sec_shards.insider_window_summary(rows, AS_OF)
    assert s == {"buys": 1, "sells": 1, "buyValue": 50.0, "sellValue": 40.0}


def test_add_changes_vs_previous_shard():
    rows = [
        {"cik": 1, "name": "A", "shares": 200, "value": 2.0},
        {"cik": 2, "name": "B", "shares": 100, "value": 1.0},
        {"cik": 3, "name": "C", "shares": 50, "value": 0.5},
    ]
    prev = {"period": "2026-06-30", "rows": [{"cik": 1, "shares": 100}, {"cik": 2, "shares": 100}]}
    out = sec_shards.add_changes(rows, prev, "2026-09-30", 1000, True)
    assert (out[0]["changeShares"], out[0]["changeType"], out[0]["pctOfShares"]) == (100, "ADDED", 20.0)
    assert out[1]["changeType"] == "UNCHANGED"
    assert out[2]["changeShares"] is None and out[2]["changeType"] is None  # not in previous top-N
    assert sec_shards.add_changes(rows, prev, "2026-09-30", 1000, False)[0]["pctOfShares"] is None
    same = {"period": "2026-09-30", "rows": [{"cik": 1, "shares": 200, "changeShares": 7, "changeType": "ADDED"}]}
    assert sec_shards.add_changes(rows, same, "2026-09-30", None, True)[0]["changeShares"] == 7


def _patch_sec(monkeypatch, sub, counters):
    monkeypatch.setattr(sec_facts, "_get_json", lambda url, *a, **k: sub)

    def facts(cik, max_age_hours=20):
        counters["facts"] += 1
        return _facts()

    monkeypatch.setattr(sec_facts, "company_facts", facts)

    def rows(cik, refs):
        counters["form4"] += len(refs)
        return [
            {"transaction_date": "2026-12-19", "transaction_code": "S", "shares_change": 1,
             "transaction_price": 2.0, "name": "N", "title": "T", "accession": r.accession,
             "is10b5_1": False, "filed": r.filed}
            for r in refs
        ]

    monkeypatch.setattr(sec_form4, "fetch_rows", rows)


def test_build_shard_is_incremental(monkeypatch, tmp_path):
    counters = {"facts": 0, "form4": 0}
    sub = _sub()
    _patch_sec(monkeypatch, sub, counters)
    first = sec_shards.build_shard("AAA", 1, None, AS_OF, None, False)
    assert counters == {"facts": 1, "form4": 1}
    assert first["insiders"]["summary"]["sells"] == 1 and first["sourceFiling"]["accession"] == "0000-26-000100"
    assert sec_shards.write_shard(first, tmp_path) is True
    # Same filings: no companyfacts refetch, no Form 4 refetch, shard not rewritten.
    prev = sec_shards.read_shard("AAA", tmp_path)
    again = sec_shards.build_shard("AAA", 1, prev, AS_OF + dt.timedelta(days=1), None, False)
    assert counters == {"facts": 1, "form4": 1}
    assert again["generatedAt"] == prev["generatedAt"]
    # CR-9: a new day with unchanged content must not rewrite the file (insiders.asOf kept).
    assert sec_shards.write_shard(again, tmp_path) is False
    assert again["insiders"]["asOf"] == prev["insiders"]["asOf"]
    # A new Form 4 and a new 10-Q: only the new accession is fetched, facts are refetched.
    sub2 = _sub(form4=(("0001-26-000001", "2026-12-20"), ("0001-26-000002", "2026-12-24")), tenq="0000-26-000200")
    _patch_sec(monkeypatch, sub2, counters)
    third = sec_shards.build_shard("AAA", 1, prev, AS_OF, None, False)
    assert counters == {"facts": 2, "form4": 2}
    assert len(third["insiders"]["rows"]) == 2


def test_failed_form4_is_retried_not_marked_seen(monkeypatch):
    counters = {"facts": 0, "form4": 0}
    _patch_sec(monkeypatch, _sub(), counters)

    def boom(cik, refs):
        raise sec_facts.SecError("down")

    monkeypatch.setattr(sec_form4, "fetch_rows", boom)
    shard = sec_shards.build_shard("AAA", 1, None, AS_OF, None, False)
    assert shard["insiders"]["accessions"] == [] and "error" in shard["insiders"]


def test_build_shards_never_raises_and_keeps_going(monkeypatch, tmp_path):
    counters = {"facts": 0, "form4": 0}
    _patch_sec(monkeypatch, _sub(), counters)
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {"AAA": 1, "BBB": 2, "GOOG": 3, "GOOGL": 3})
    res = sec_shards.build_shards(["AAA", "ZZZ", "BBB"], shard_dir=tmp_path, with_holders=False, as_of=AS_OF)
    assert res["written"] == 2 and any("ZZZ" in e for e in res["errors"])
    idx = json.loads((tmp_path / "_index.json").read_text())
    assert idx["count"] == 2


def test_build_shards_circuit_breaker(monkeypatch, tmp_path):
    def boom(url, *a, **k):
        raise sec_facts.SecError("down")

    monkeypatch.setattr(sec_facts, "_get_json", boom)
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {f"T{i}": i for i in range(1, 12)})
    res = sec_shards.build_shards([f"T{i}" for i in range(1, 12)], shard_dir=tmp_path, with_holders=False)
    assert res["written"] == 0
    assert sum("skipped" in e for e in res["errors"]) == 11 - sec_shards.MAX_CONSECUTIVE_FAILURES


def test_sec_gates_only_sec_sourced():
    row = {"checks": [
        {"code": "G1", "result": "PASS", "value": "v", "source": "SEC XBRL, quarter ended 2026-09-30", "as_of": "2026-09-30"},
        {"code": "G4", "result": "PASS", "value": "v", "source": "Yahoo consensus", "as_of": "2026-12-26"},
    ]}
    assert [g["code"] for g in sec_shards.sec_gates(row)] == ["G1"]
    assert sec_shards.sec_gates(None) == []


# --------------------------------------------------------------------------- insider context via SEC


def test_insider_context_default_fetcher_is_sec(monkeypatch):
    seen = {}
    monkeypatch.setattr(sec_facts, "ticker_to_cik", lambda t: 42)

    def fake(cik, as_of, days=90):
        seen["args"] = (cik, days)
        return [{"transaction_code": "P", "shares_change": 10, "transaction_price": 5.0,
                 "transaction_date": dt.date.today().isoformat()}]

    monkeypatch.setattr(sec_form4, "fetch_form4", fake)
    ctx = insider_context.build_context("AAA", dt.date.today())
    assert seen["args"] == (42, 90)
    assert ctx["source"] == "SEC Form 4" and ctx["insiderBuys90d"] == 1 and ctx["insiderBuyValue90d"] == 50.0


def test_insider_context_unknown_ticker_nulls_not_raises(monkeypatch):
    monkeypatch.setattr(sec_facts, "ticker_to_cik", lambda t: None)
    ctx = insider_context.build_context("ZZZ", dt.date.today())
    assert ctx["insiderBuys90d"] is None and "error" in ctx


def _eps_facts(rows):
    return {"facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": rows}}}}}


def _eps(fy, val, filed):
    return {"start": f"{fy}-01-01", "end": f"{fy}-12-31", "val": val, "form": "10-K", "filed": filed}


def test_statements_eps_single_split_basis():
    # 4:1 split in 2020. FY2017 only appears in the pre-split filing; FY2018/19 are restated later.
    rows = [
        _eps(2017, 8.0, "2019-02-01"), _eps(2018, 12.0, "2019-02-01"), _eps(2019, 16.0, "2019-02-01"),
        _eps(2018, 3.0, "2021-02-01"), _eps(2019, 4.0, "2021-02-01"), _eps(2020, 5.0, "2021-02-01"),
    ]
    a = sec_facts.statements(_eps_facts(rows))["annual"]
    assert a["periods"] == ["2017-12", "2018-12", "2019-12", "2020-12"]
    assert a["lines"]["epsDiluted"] == [2.0, 3.0, 4.0, 5.0]


def test_statements_eps_single_restatement_is_not_a_split():
    rows = [_eps(2018, 12.0, "2019-02-01"), _eps(2019, 4.0, "2019-02-01"),
            _eps(2018, 3.0, "2020-02-01"), _eps(2019, 4.0, "2020-02-01")]
    assert sec_facts.statements(_eps_facts(rows))["annual"]["lines"]["epsDiluted"] == [3.0, 4.0]


def test_unscreened_ticker_loses_stale_gates_but_failed_screen_keeps_them(monkeypatch, tmp_path):
    # CR-12: DTE kept G1 PASS from 2018 because a ticker absent from policy_rows fell back to
    # the previous shard's gates forever.
    counters = {"facts": 0, "form4": 0}
    _patch_sec(monkeypatch, _sub(), counters)
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {"AAA": 1, "BBB": 2})
    old = [{"code": "G1", "result": "PASS", "value": "+20%", "source": "SEC XBRL", "asOf": "2018-03-31"}]
    for t in ("AAA", "BBB"):
        shard = sec_shards.build_shard(t, 1, None, AS_OF, None, False, old)
        sec_shards.write_shard(shard, tmp_path)
    row = {"ticker": "AAA", "checks": [{"code": "G1", "result": "FAIL", "value": "+5%", "source": "SEC XBRL, quarter ended 2026-09-30", "as_of": "2026-09-30"}]}
    sec_shards.build_shards(["AAA", "BBB"], shard_dir=tmp_path, with_holders=False, as_of=AS_OF, policy_rows=[row])
    assert sec_shards.read_shard("AAA", tmp_path)["gates"][0]["result"] == "FAIL"
    assert sec_shards.read_shard("BBB", tmp_path)["gates"] == []
    # No screen this run (failed): previous gates stay.
    sec_shards.write_shard({**sec_shards.read_shard("BBB", tmp_path), "gates": old}, tmp_path)
    sec_shards.build_shards(["BBB"], shard_dir=tmp_path, with_holders=False, as_of=AS_OF, policy_rows=None)
    assert sec_shards.read_shard("BBB", tmp_path)["gates"] == old
