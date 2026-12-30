"""CR-11: stage 2 has an SEC breaker and time budget; read-time socket errors become SecError."""

import http.client
import io
import time

import pytest

from adapters import sec_facts
from adapters.sec_facts import Fundamentals
from orchestration import policy_screen as ps


def test_breaker_skips_sec_after_consecutive_failures(monkeypatch):
    calls = []

    def failing(t):
        calls.append(t)
        return Fundamentals(t, None, "UNVERIFIED: SEC request failed after 4 tries: URLError")

    monkeypatch.setattr(ps, "get_fundamentals", failing)
    for i in range(ps.SEC_BREAKER_AFTER + 3):
        f = ps._sec_fundamentals(f"T{i}")
    assert len(calls) == ps.SEC_BREAKER_AFTER
    assert f.source.startswith("UNVERIFIED: SEC skipped (circuit breaker")


def test_success_resets_consecutive_count(monkeypatch):
    seq = iter(["UNVERIFIED: SEC request failed after 4 tries: URLError", "SEC XBRL"] * 10)
    monkeypatch.setattr(ps, "get_fundamentals", lambda t: Fundamentals(t, 1, next(seq)))
    for i in range(20):
        ps._sec_fundamentals(f"T{i}")
    assert not ps.SECSTATS.tripped


def test_deadline_skips_sec(monkeypatch):
    monkeypatch.setattr(ps, "get_fundamentals", lambda t: pytest.fail("SEC must not be called"))
    ps.SECSTATS.deadline = time.monotonic() - 1
    assert "time budget" in ps._sec_fundamentals("AAA").source


def test_incomplete_read_becomes_sec_error(monkeypatch):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            raise http.client.IncompleteRead(b"partial")

    monkeypatch.setenv("FINTEL_SEC_CONTACT", "Test test@example.com")
    monkeypatch.setattr(sec_facts.urllib.request, "urlopen", lambda req, timeout=None: Resp())
    monkeypatch.setattr(sec_facts.time, "sleep", lambda s: None)
    with pytest.raises(sec_facts.SecError, match="IncompleteRead"):
        sec_facts._get_bytes("https://data.sec.gov/x.json", retries=2)
