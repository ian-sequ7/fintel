"""Regression: the generator's macro export runs end to end (replaces the old map_trend test).

The Dec 28 refresh crash came from undefined names in this script; loading the module and
building a report exercises the macro path without any network calls.
"""
import importlib.util
import sys
from pathlib import Path


def _load():
    p = Path(__file__).resolve().parent.parent / "scripts" / "generate_frontend_data.py"
    spec = importlib.util.spec_from_file_location("gfd_export_under_test", p)
    m = importlib.util.module_from_spec(spec)
    argv = sys.argv
    try:
        sys.argv = ["gfd"]
        spec.loader.exec_module(m)
    finally:
        sys.argv = argv
    return m


def test_generator_macro_export_end_to_end():
    m = _load()
    indicators = [{"id": "DGS10", "name": "10-year Treasury", "value": 5.04, "change3m": -0.14,
                   "direction": "down", "status": "context", "source": "FRED"}]
    alarm = {"status": "INCOMPLETE", "signals": [], "missing": ["VTI"], "errors": [], "stale": []}
    screen = {"generatedAt": "2026-12-29T00:00:00+00:00", "counts": {}, "rows": []}
    report = m.generate_report_json(indicators, alarm, screen)
    assert report["macro"]["indicators"] == indicators
    assert report["macro"]["ruleC"]["status"] == "INCOMPLETE"
    assert "policyScreen" in report
