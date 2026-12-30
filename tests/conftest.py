"""Fixtures shared by the live sidecar test modules."""

import os
import tempfile
import threading
from types import SimpleNamespace

# Before live_server is imported: its local caches (data/local/caps.json, sectors.json) must
# resolve to a throwaway dir for the whole session. A heatmap caps thread that outlives a
# test's monkeypatch once overwrote the owner's real caps cache with fixture values.
os.environ["FINTEL_LOCAL_DIR"] = tempfile.mkdtemp(prefix="fintel-test-local-")

import pytest  # noqa: E402

from adapters.cache import PersistentCache  # noqa: E402
from presentation import live_server as ls  # noqa: E402
from tests._live_fakes import FakeTicker  # noqa: E402


@pytest.fixture
def svc(tmp_path, monkeypatch):
    FakeTicker.calls = []
    FakeTicker.fail = False
    fake_yf = SimpleNamespace(
        Ticker=FakeTicker,
        Search=lambda sym, news_count=15: SimpleNamespace(
            news=[{"title": "T", "publisher": "P", "link": "http://l", "providerPublishTime": 1798324502, "relatedTickers": [sym]}]
        ),
    )
    monkeypatch.setattr(ls, "yf", fake_yf)
    return ls.LiveService(cache=PersistentCache(tmp_path / "c.db"))


@pytest.fixture
def base_url(svc):
    server = ls.create_server(0, svc)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True, scope="session")
def _real_local_cache_untouched():
    """Fail the session if any test writes to the owner's real data/local cache."""
    real = ls.ROOT / "data" / "local"
    assert ls.LOCAL_DIR != real, "FINTEL_LOCAL_DIR must redirect live_server's local cache in tests"

    def snap():
        return {p.name: p.stat().st_mtime_ns for p in real.glob("*")} if real.exists() else {}

    before = snap()
    yield
    assert snap() == before, "a test modified data/local (real caps/sectors cache)"


@pytest.fixture(autouse=True)
def _reset_sec_stage2_breaker():
    from orchestration import policy_screen

    policy_screen.SECSTATS.reset()
    yield
    policy_screen.SECSTATS.reset()
