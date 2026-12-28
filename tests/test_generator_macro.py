"""Regression: the generator's macro export must not raise NameError (map_trend/Trend went missing in #13)."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

from domain import Trend


def _load():
    p = Path(__file__).resolve().parent.parent / "scripts" / "generate_frontend_data.py"
    spec = importlib.util.spec_from_file_location("gfd_under_test", p)
    m = importlib.util.module_from_spec(spec)
    argv = sys.argv
    try:
        sys.argv = ["gfd"]
        spec.loader.exec_module(m)
    finally:
        sys.argv = argv
    return m


def test_map_trend_and_indicator_export():
    m = _load()
    assert m.map_trend(Trend.RISING) == "up" and m.map_trend(Trend.FALLING) == "down"
    assert m.map_trend(Trend.STABLE) == "flat"
    ind = SimpleNamespace(series_id="DGS10", name="10Y", current_value=4.2, previous_value=4.1, unit="%", trend=Trend.RISING)
    out = m.indicator_to_frontend(ind)
    assert out["trend"] == "up" and out["source"] == "FRED"
