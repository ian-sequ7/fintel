"""SEC lookup, document cache and the CLI, with SEC and Claude mocked (no network, no key)."""

import importlib.util
import json
from pathlib import Path

import pytest

from adapters import sec_facts
from filing_reader import sec
from tests.test_filing_reader_core import ACQ, RF_KEPT, RF_NEW, RF_OLD, FakeClient, _html, _item

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "filing_reader.py"

SUBMISSIONS = {"filings": {"recent": {
    "accessionNumber": ["0000000001-26-000004", "0000000001-26-000003", "0000000001-26-000002", "0000000001-26-000001"],
    "form": ["8-K", "10-Q", "10-K", "10-Q"],
    "filingDate": ["2026-11-01", "2026-10-28", "2026-07-30", "2026-04-29"],
    "primaryDocument": ["e.htm", "q2.htm", "k.htm", "q1.htm"],
}}}


@pytest.fixture
def fetched(monkeypatch):
    urls: list[str] = []

    def get_text(url, max_bytes=None):
        urls.append(url)
        return _html([RF_KEPT, RF_NEW] if url.endswith("q2.htm") else [RF_KEPT, RF_OLD])

    monkeypatch.setattr(sec_facts, "ticker_to_cik", lambda t: 1)
    monkeypatch.setattr(sec_facts, "_get_json", lambda url: SUBMISSIONS)
    monkeypatch.setattr(sec_facts, "get_text", get_text)
    return urls


@pytest.fixture
def cli(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("filing_reader_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "OUTPUT_DIR", tmp_path)
    monkeypatch.delenv("FINTEL_FILING_MODEL", raising=False)
    for name in module.KEY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return module


def test_latest_and_prior_same_form(fetched):
    latest, prior, amended = sec.latest_and_prior("TEST")
    assert amended == []
    assert (latest.document, prior.document) == ("q2.htm", "q1.htm")
    assert latest.url == "https://www.sec.gov/Archives/edgar/data/1/000000000126000003/q2.htm"
    assert sec.latest_and_prior("TEST", "10-K")[0].document == "k.htm"


def test_document_cache(fetched, tmp_path):
    latest, _, _ = sec.latest_and_prior("TEST")
    assert sec.fetch_document(latest, tmp_path) == sec.fetch_document(latest, tmp_path)
    assert len(fetched) == 1


def test_dry_run_makes_no_client(fetched, cli, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_make_client", lambda key_env: pytest.fail("client built in dry run"))
    assert cli.main(["test", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "No API call made" in out and "risk_factors_added" in out
    assert not (cli.OUTPUT_DIR / "TEST").exists()


def test_run_writes_outputs_and_reuses_them(fetched, cli, monkeypatch, capsys):
    client = FakeClient([_item(ACQ), _item("A fabricated quote that is nowhere in the filing.")])
    monkeypatch.setattr(cli, "_make_client", lambda key_env: client)
    assert cli.main(["TEST"]) == 0
    saved = cli.OUTPUT_DIR / "TEST" / "0000000001-26-000003.json"
    result = json.loads(saved.read_text())
    assert [i["quote"] for i in result["items"]] == [ACQ]
    assert len(result["dropped"]) == 1
    summary = saved.with_suffix(".md").read_text()
    assert ACQ in summary and "fabricated" not in summary

    assert cli.main(["TEST"]) == 0
    assert len(client.created) == 1 and len(fetched) == 2
    assert "Already read" in capsys.readouterr().out


def test_missing_key_is_reported(fetched, cli, capsys):
    assert cli.main(["TEST"]) == 1
    assert "no API key" in capsys.readouterr().err


def test_bad_ticker_rejected(cli):
    with pytest.raises(SystemExit):
        cli.main(["../x"])


def test_newer_amendment_is_warned_and_recorded(fetched, cli, monkeypatch, capsys):
    recent = {k: list(v) for k, v in SUBMISSIONS["filings"]["recent"].items()}
    for key, value in zip(recent, ["0000000001-26-000005", "10-Q/A", "2026-11-15", "a.htm"]):
        recent[key].insert(0, value)
    monkeypatch.setattr(sec_facts, "_get_json", lambda url: {"filings": {"recent": recent}})
    monkeypatch.setattr(cli, "_make_client", lambda key_env: FakeClient())
    assert cli.main(["TEST"]) == 0
    assert "WARNING: newer 10-Q/A filed 2026-11-15" in capsys.readouterr().out
    saved = cli.OUTPUT_DIR / "TEST" / "0000000001-26-000003.json"
    assert [a["form"] for a in json.loads(saved.read_text())["newer_amendments"]] == ["10-Q/A"]
    assert "newer 10-Q/A" in saved.with_suffix(".md").read_text()
    assert sec.latest_and_prior("TEST", "10-K")[2] == []


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_max_cost_must_be_finite_and_positive(cli, value):
    with pytest.raises(SystemExit):
        cli.main(["TEST", f"--max-cost={value}"])


def test_client_does_not_retry(cli, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    assert cli._make_client(None).max_retries == 0
