"""Phase B follow-ups: run cache, holders skip, deadline, gate allowlist, breaker, YTD, partial value."""

from __future__ import annotations

import datetime as dt
import io
import json
import zipfile

from adapters import sec_13f_dataset as ds
from adapters import sec_facts, sec_form4
from orchestration import insider_context, sec_shards

AS_OF = dt.date(2026, 12, 26)


def _sub(accs=(("0001-26-000001", "2026-12-20"),)):
    return {
        "filings": {
            "recent": {
                "accessionNumber": [a for a, _ in accs] + ["0000-26-000100"],
                "form": ["4"] * len(accs) + ["10-Q"],
                "filingDate": [d for _, d in accs] + ["2026-11-01"],
                "primaryDocument": ["xslF345X06/form4.xml"] * len(accs) + ["q.htm"],
            }
        }
    }


# ------------------------------------------------------------------ item 2: run cache


def test_run_cache_fetches_submissions_and_xml_once(monkeypatch):
    calls = {"json": 0, "text": 0}

    def get_json(url, *a, **k):
        calls["json"] += 1
        return _sub()

    def get_text(url, *a, **k):
        calls["text"] += 1
        return "<ownershipDocument></ownershipDocument>"

    monkeypatch.setattr(sec_facts, "_get_json", get_json)
    monkeypatch.setattr(sec_facts, "get_text", get_text)
    sec_form4.enable_run_cache()
    try:
        sec_form4.fetch_form4(1, AS_OF)
        sec_form4.fetch_form4(1, AS_OF)
        assert sec_form4.get_submissions(1)["filings"]["recent"]["form"][0] == "4"
    finally:
        sec_form4.disable_run_cache()
    assert calls == {"json": 1, "text": 1}


def test_no_cache_by_default(monkeypatch):
    calls = {"json": 0}

    def get_json(url, *a, **k):
        calls["json"] += 1
        return _sub()

    monkeypatch.setattr(sec_facts, "_get_json", get_json)
    sec_form4.get_submissions(1)
    sec_form4.get_submissions(1)
    assert calls["json"] == 2


# ------------------------------------------------------------------ item 3: period with most filings


def _zip_with_submissions(tsv: str) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", tsv)
    return zipfile.ZipFile(io.BytesIO(buf.getvalue()))


def test_read_submissions_uses_period_with_most_filings():
    head = "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\tPERIODOFREPORT\n"
    tsv = head + "".join(
        f"A{i}\t10-NOV-2026\t13F-HR\t{i}\t30-SEP-2026\n" for i in range(3)
    )
    tsv += "STRAY\t10-NOV-2026\t13F-HR\t99\t31-DEC-2026\n"  # one forward-dated filing
    period, subs = ds.read_submissions(_zip_with_submissions(tsv))
    assert period == "2026-09-30" and len(subs) == 3


# ------------------------------------------------------------------ item 4: ticker map


def test_ticker_cik_map_normalises_dot(monkeypatch):
    data = {"0": {"ticker": "BRK-B", "cik_str": 1067983}, "1": {"ticker": "aapl", "cik_str": 320193}}
    monkeypatch.setattr(sec_facts, "_cached", lambda *a, **k: data)
    m = sec_facts.ticker_cik_map()
    assert m["BRK-B"] == 1067983 and m["AAPL"] == 320193
    # Same normalisation as ticker_to_cik("BRK.B"), which maps '.' to '-'.
    monkeypatch.setattr(sec_facts, "_cached", lambda *a, **k: data | {"2": {"ticker": "BRK.B", "cik_str": 5}})
    assert sec_facts.ticker_cik_map()["BRK-B"] == 5


def test_build_shards_looks_up_dotted_ticker(monkeypatch, tmp_path):
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {"BRK-B": 7})
    seen = []
    monkeypatch.setattr(sec_shards, "build_shard", lambda t, cik, *a, **k: seen.append((t, cik)) or {"ticker": t, "schema": 1})
    sec_shards.build_shards(["BRK.B"], shard_dir=tmp_path, with_holders=False, as_of=AS_OF)
    assert seen == [("BRK.B", 7)]


# ------------------------------------------------------------------ item 5: partial value


def test_insider_summary_flags_partial_value():
    rows = [
        {"transaction_date": "2026-12-19", "transaction_code": "S", "shares_change": 10, "transaction_price": 2.0},
        {"transaction_date": "2026-12-20", "transaction_code": "P", "shares_change": 5, "transaction_price": None},
    ]
    s = sec_shards.insider_window_summary(rows, AS_OF)
    assert s["valuePartial"] is True and s["buys"] == 1 and s["buyValue"] == 0.0 and s["sellValue"] == 20.0
    assert "valuePartial" not in sec_shards.insider_window_summary(rows[:1], AS_OF)
    # A priceless non-P/S row does not make the value partial.
    grant = [{"transaction_date": "2026-12-19", "transaction_code": "A", "shares_change": 5, "transaction_price": None}]
    assert "valuePartial" not in sec_shards.insider_window_summary(grant, AS_OF)


# ------------------------------------------------------------------ item 1: holders skip


def _stub_build(monkeypatch):
    built = []

    def fake(t, cik, prev, as_of, holders, multi, gates=None):
        built.append((t, holders))
        return {"ticker": t, "schema": 1, "n": len(built)}

    monkeypatch.setattr(sec_shards, "build_shard", fake)
    monkeypatch.setattr(sec_facts, "ticker_cik_map", lambda: {"AAA": 1, "BBB": 2})
    return built


def _holders(name="zip1.zip"):
    return {"period": "2026-09-30", "datasetFile": name, "byTicker": {}, "errors": []}


def test_holders_skipped_when_dataset_unchanged_and_shards_exist(monkeypatch, tmp_path):
    _stub_build(monkeypatch)
    monkeypatch.setattr(sec_shards, "newest_dataset_name", lambda: "zip1.zip")
    loads = []
    monkeypatch.setattr(sec_shards, "load_holders", lambda u: loads.append(1) or _holders())
    sec_shards.build_shards(["AAA", "BBB"], shard_dir=tmp_path, as_of=AS_OF)
    assert len(loads) == 1
    assert json.loads((tmp_path / "_index.json").read_text())["holdersDataset"] == "zip1.zip"
    sec_shards.build_shards(["AAA", "BBB"], shard_dir=tmp_path, as_of=AS_OF)
    assert len(loads) == 1  # skipped: same zip, both shards exist
    idx = json.loads((tmp_path / "_index.json").read_text())
    assert idx["holdersDataset"] == "zip1.zip" and idx["holdersPeriod"] == "2026-09-30"
    # New zip name: loaded again.
    monkeypatch.setattr(sec_shards, "newest_dataset_name", lambda: "zip2.zip")
    sec_shards.build_shards(["AAA", "BBB"], shard_dir=tmp_path, as_of=AS_OF)
    assert len(loads) == 2


def test_holders_loaded_when_a_shard_is_missing(monkeypatch, tmp_path):
    _stub_build(monkeypatch)
    monkeypatch.setattr(sec_shards, "newest_dataset_name", lambda: "zip1.zip")
    (tmp_path / "_index.json").write_text(json.dumps({"holdersDataset": "zip1.zip"}))
    (tmp_path / "AAA.json").write_text(json.dumps({"schema": 1, "ticker": "AAA"}))  # BBB missing
    loads = []
    monkeypatch.setattr(sec_shards, "load_holders", lambda u: loads.append(1) or _holders())
    sec_shards.build_shards(["AAA", "BBB"], shard_dir=tmp_path, as_of=AS_OF)
    assert loads == [1]


def test_holders_dataset_not_recorded_after_a_skipped_ticker(monkeypatch, tmp_path):
    _stub_build(monkeypatch)
    monkeypatch.setattr(sec_shards, "newest_dataset_name", lambda: "zip1.zip")
    monkeypatch.setattr(sec_shards, "load_holders", lambda u: _holders())
    sec_shards.build_shards(["AAA", "BBB"], shard_dir=tmp_path, as_of=AS_OF, time_budget_s=-1)
    idx = json.loads((tmp_path / "_index.json").read_text())
    assert "holdersDataset" not in idx or idx["holdersDataset"] is None


# ------------------------------------------------------------------ item 7: untested reviewer changes


def test_deadline_stops_the_loop(monkeypatch, tmp_path):
    built = _stub_build(monkeypatch)
    res = sec_shards.build_shards(
        ["AAA", "BBB"], shard_dir=tmp_path, with_holders=False, as_of=AS_OF, deadline=0.0
    )
    assert built == []
    assert sum("time budget exceeded" in e for e in res["errors"]) == 2


def test_holders_skipped_when_under_min_remaining(monkeypatch, tmp_path):
    import time

    _stub_build(monkeypatch)
    monkeypatch.setattr(sec_shards, "newest_dataset_name", lambda: pytest_fail())
    called = []
    monkeypatch.setattr(sec_shards, "load_holders", lambda u: called.append(1))
    deadline = time.monotonic() + sec_shards.HOLDERS_MIN_REMAINING_S - 100
    res = sec_shards.build_shards(["AAA"], shard_dir=tmp_path, as_of=AS_OF, deadline=deadline)
    assert called == [] and any("13F data set skipped" in e for e in res["errors"])
    # With plenty of time left the data set is loaded.
    monkeypatch.setattr(sec_shards, "newest_dataset_name", lambda: "z.zip")
    monkeypatch.setattr(sec_shards, "load_holders", lambda u: called.append(1) or _holders("z.zip"))
    sec_shards.build_shards(
        ["AAA"], shard_dir=tmp_path, as_of=AS_OF, deadline=time.monotonic() + sec_shards.HOLDERS_MIN_REMAINING_S + 600
    )
    assert called == [1]


def pytest_fail():
    raise AssertionError("must not be reached")


def test_gate_allowlist_ignores_source_prefix_and_other_codes():
    def chk(code, source):
        return {"code": code, "result": "PASS", "value": "v", "source": source, "as_of": "2026-12-26"}

    row = {"checks": [chk(c, "SEC XBRL") for c in ("G1", "G2", "G3", "G5", "G4", "G6", "G7")]
           + [chk("G8", "SEC Form 4")]}
    assert [g["code"] for g in sec_shards.sec_gates(row)] == ["G1", "G2", "G3", "G5"]
    # Allowlisted code with a non-SEC source is dropped too.
    assert sec_shards.sec_gates({"checks": [chk("G1", "Yahoo")]}) == []


def test_insider_breaker_after_four_failures():
    calls = []

    def fetch(t, days):
        calls.append(t)
        raise RuntimeError("down")

    rows = [{"ticker": f"T{i}", "verdict": "PASS"} for i in range(8)]
    insider_context.attach_context(rows, fetch=fetch, as_of=AS_OF)
    assert len(calls) == insider_context.MAX_CONSECUTIVE_FAILURES == 4
    assert all("error" in r["context"] for r in rows)
    assert rows[-1]["context"]["error"] == "skipped: SEC unavailable"
    assert rows[-1]["context"]["insiderBuys90d"] is None


def test_insider_breaker_resets_on_success():
    seq = iter([False, False, True, False, False, False, False, True])

    def fetch(t, days):
        if next(seq):
            return []
        raise RuntimeError("down")

    rows = [{"ticker": f"T{i}", "verdict": "PASS"} for i in range(8)]
    insider_context.attach_context(rows, fetch=fetch, as_of=AS_OF)
    assert "error" not in rows[2]["context"]  # success reset the counter
    assert rows[7]["context"].get("error") == "skipped: SEC unavailable"


# ------------------------------------------------------------------ YTD differencing


def _d(start, end, val, filed="2025-01-01"):
    return {"start": start, "end": end, "val": val, "form": "10-Q", "filed": filed}


def test_quarterly_ytd_differencing_6m_minus_q1_and_9m_minus_6m():
    # Cash-flow style: only YTD facts for Q2 and Q3, Q1 is a direct 3-month fact.
    gaap = {"X": {"units": {"USD": [
        _d("2024-01-01", "2024-03-31", 100),
        _d("2024-01-01", "2024-06-30", 250),   # 6M
        _d("2024-01-01", "2024-09-30", 420),   # 9M
    ]}}}
    q = sec_facts.quarterly(gaap, ["X"])
    assert q == {"2024-03-31": 100, "2024-06-30": 150, "2024-09-30": 170}


def test_quarterly_ytd_without_prior_period_is_dropped():
    gaap = {"X": {"units": {"USD": [_d("2024-01-01", "2024-09-30", 420)]}}}
    assert sec_facts.quarterly(gaap, ["X"]) == {}


def test_statements_version_forces_refetch(monkeypatch):
    """A shard built by an older statements() is re-extracted even if the filing is unchanged."""
    import datetime as dt
    from orchestration import sec_shards as ss

    sub = {"filings": {"recent": {"form": ["10-K"], "accessionNumber": ["0000000001-26-000001"],
                                  "filingDate": ["2026-11-01"], "primaryDocument": ["x.htm"]}}}
    monkeypatch.setattr(ss.sec_form4, "get_submissions", lambda cik: sub)
    monkeypatch.setattr(ss.sec_form4, "list_form4", lambda sub, since: [])
    calls = []
    monkeypatch.setattr(ss.sec_facts, "company_facts", lambda cik, max_age_hours=0: calls.append(cik) or {})
    monkeypatch.setattr(ss.sec_facts, "statements", lambda facts: {"annual": {}, "quarterly": {}})
    monkeypatch.setattr(ss, "shares_outstanding", lambda facts: None)
    src = ss.newest_source_filing(sub)
    prev = {"sourceFiling": src, "financials": {"annual": {}, "quarterly": {}}, "insiders": None}
    out = ss.build_shard("T", 1, prev, dt.date(2026, 12, 26), None, False)
    assert calls == [1] and out["financials"]["version"] == ss.STATEMENTS_VERSION
    calls.clear()
    ss.build_shard("T", 1, out, dt.date(2026, 12, 26), None, False)
    assert calls == []
