"""Fixtures shared by the live sidecar test modules."""

import threading
from types import SimpleNamespace

import pytest

from adapters.cache import PersistentCache
from presentation import live_server as ls
from tests._live_fakes import FakeTicker


@pytest.fixture
def svc(tmp_path, monkeypatch):
    FakeTicker.calls = []
    FakeTicker.fail = False
    fake_yf = SimpleNamespace(
        Ticker=FakeTicker,
        Search=lambda sym, news_count=15: SimpleNamespace(
            news=[{"title": "T", "publisher": "P", "link": "http://l", "providerPublishTime": 1798324502}]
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
