"""Terminal wiring: sidecar health probe and the 3y daily range used for SMA200 lookback."""

from tests.test_live_server import _get, base_url, svc  # noqa: F401


def test_health_probe(base_url):
    status, body = _get(f"{base_url}/health")
    assert status == 200
    assert body["status"] == "ok"
    assert body["marketState"] in {"PRE", "REGULAR", "POST", "CLOSED"}


def test_3y_is_daily_range(base_url):
    status, body = _get(f"{base_url}/chart/AAPL?range=3y")
    assert status == 200
    assert body["interval"] == "1d" and body["intraday"] is False
