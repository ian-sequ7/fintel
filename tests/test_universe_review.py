import json
import time

import pytest

from orchestration import universe_builder as ub


def test_ensure_universe_never_raises_when_write_fails(tmp_path, monkeypatch):
    p = tmp_path / "missing_dir" / "u.json"  # parent absent: write_text raises OSError
    monkeypatch.setattr(ub, "build", lambda *a: {"generatedAt": "2026-01-01T00:00:00+00:00", "tickers": [{"ticker": "A"}]})
    assert ub.ensure_universe(path=p) is None


def test_read_universe_rejects_non_object(tmp_path):
    p = tmp_path / "u.json"
    p.write_text(json.dumps([1, 2]))
    assert ub.read_universe(p) is None


def test_screener_hang_is_bounded():
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        ub._run_with_timeout(lambda: time.sleep(5) or [], 0.2)
    assert time.monotonic() - t0 < 2


def test_no_fallback_reraises_screen_failure(monkeypatch):
    def boom():
        raise RuntimeError("screen down")

    monkeypatch.setattr(ub, "screen_us_large_caps", boom)
    with pytest.raises(RuntimeError):
        ub.build(allow_fallback=False)
