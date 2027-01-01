"""Fetch script: index cache staleness, failure reporting, atomic writes. No network."""

import datetime as dt
import json
import os
from pathlib import Path

import pytest

from scripts import universe_history_fetch_frames as script
from universe_history.files import write_atomic

ROW = "1|X|10-K|2026-12-22|edgar/data/1/a.txt"


@pytest.fixture
def fetched(monkeypatch):
    urls = []

    def get_text(url):
        urls.append(url.split("full-index/")[1])
        return ROW

    monkeypatch.setattr(script.sec_facts, "get_text", get_text)
    monkeypatch.setattr(script.config, "YEARS", range(2026, 2027))
    return urls


def _cache(index_dir, written: dt.date):
    index_dir.mkdir(exist_ok=True)
    stamp = dt.datetime.combine(written, dt.time(12)).timestamp()
    for q in range(1, 5):
        path = index_dir / f"2026Q{q}.idx"
        path.write_text(ROW)
        os.utime(path, (stamp, stamp))


def test_partial_quarter_is_refetched(tmp_path, fetched):
    _cache(tmp_path, dt.date(2026, 12, 20))
    assert script._download_index(tmp_path, dt.date(2027, 1, 5), refresh=False) == []
    assert fetched == [
        "2026/QTR4/xbrl.idx",
        "2027/QTR1/xbrl.idx",
    ]  # 2027 Q1 is still open


def test_settled_quarter_is_kept_unless_refresh(tmp_path, fetched):
    _cache(tmp_path, dt.date(2027, 1, 6))
    script._download_index(tmp_path, dt.date(2027, 2, 1), refresh=False)
    assert fetched == ["2027/QTR1/xbrl.idx"]  # only the open quarter
    script._download_index(tmp_path, dt.date(2027, 2, 1), refresh=True)
    assert len(fetched) == 1 + 5  # all of 2026 plus the open quarter


def test_failed_frame_is_reported_with_nonzero_exit(tmp_path, monkeypatch, capsys):
    def get_text(url):
        if "CY2015Q2I" in url:
            raise script.sec_facts.SecError("SEC 404")
        if "company_tickers" in url:
            return "{}"
        return ROW if "full-index" in url else '{"data": []}'

    (tmp_path / "supported_tickers.zip").write_bytes(b"")
    monkeypatch.setattr(script, "load_dotenv", lambda *_: None)
    monkeypatch.setattr(script.sec_facts, "_contact", lambda: "test")
    monkeypatch.setattr(script.sec_facts, "get_text", get_text)
    monkeypatch.setattr(script.bridge, "load_listings", lambda _: {})
    monkeypatch.setattr(script.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(script.sys, "argv", ["fetch"])
    assert script.main() == 1
    assert "FAILED frames: ['CY2015Q2I']" in capsys.readouterr().out
    assert not (tmp_path / "frames" / "CY2015Q2I.json").exists()


def test_interrupted_write_leaves_no_cached_file(tmp_path, monkeypatch):
    def interrupted(self, data):
        with self.open("wb") as f:
            f.write(data[:2])
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_bytes", interrupted)
    with pytest.raises(KeyboardInterrupt):
        write_atomic(tmp_path / "cache.json", "[1, 2, 3]")
    assert not (tmp_path / "cache.json").exists()


def test_submissions_are_cached_and_failures_counted(tmp_path, monkeypatch):
    def get_text(url):
        if "CIK0000000002" in url:
            raise script.sec_facts.SecError("SEC 404")
        page = '{"form": ["25"], "filingDate": ["2018-01-02"]}'
        if url.endswith("older.json"):
            return page
        return (
            '{"sic": "1", "filings": {"recent": %s, "files": [{"name": "older.json"}]}}'
            % page
        )

    monkeypatch.setattr(script.sec_facts, "get_text", get_text)
    need = [script.frames.Filer(1), script.frames.Filer(2)]
    assert script._download_evidence(tmp_path, need, {1, 2}, refresh=False) == 1
    saved = json.loads((tmp_path / "submissions" / "1.json").read_text())
    assert saved["delistings"] == ["2018-01-02", "2018-01-02"]
    # a matched filer needs only its SIC; becoming unresolved fetches the older pages
    script._download_evidence(tmp_path, [script.frames.Filer(3)], set(), refresh=False)
    path = tmp_path / "submissions" / "3.json"
    assert json.loads(path.read_text())["delistings"] == ["2018-01-02"]
    script._download_evidence(tmp_path, [script.frames.Filer(3)], {3}, refresh=False)
    assert len(json.loads(path.read_text())["delistings"]) == 2


def test_unpublished_new_quarter_is_not_a_failure(tmp_path, fetched):
    _cache(tmp_path, dt.date(2027, 1, 6))
    assert script._download_index(tmp_path, dt.date(2027, 1, 1), refresh=False) == []
    assert "2027/QTR1/xbrl.idx" not in fetched
