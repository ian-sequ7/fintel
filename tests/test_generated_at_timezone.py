"""Report timestamps must be timezone-aware (CI runs in UTC, viewers do not)."""

from datetime import datetime

import orchestration.macro_alarm as macro_alarm
import orchestration.policy_screen as policy_screen


def _assert_has_offset(value: str) -> None:
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() is not None, f"{value!r} has no UTC offset"


def _boom(*_args, **_kwargs):
    raise RuntimeError("boom")


def test_macro_alarm_error_path_generated_at_has_offset(monkeypatch):
    monkeypatch.setattr(macro_alarm, "load_config", _boom)
    _assert_has_offset(macro_alarm.build_macro_alarm()["generatedAt"])


def test_macro_alarm_success_path_generated_at_has_offset(monkeypatch):
    monkeypatch.setattr(macro_alarm, "_fetch_fred", lambda ids: ({}, []))
    monkeypatch.setattr(macro_alarm, "_fetch_prices", lambda ticker: [])
    _assert_has_offset(macro_alarm.build_macro_alarm()["generatedAt"])


def test_policy_screen_error_path_generated_at_has_offset(monkeypatch):
    monkeypatch.setattr(policy_screen, "load_config", _boom)
    _assert_has_offset(policy_screen.build_policy_screen([])["generatedAt"])


def test_policy_screen_success_path_generated_at_has_offset(monkeypatch):
    monkeypatch.setattr(policy_screen, "attach_ranks", lambda rows: None)
    monkeypatch.setattr(policy_screen, "attach_context", lambda rows: None)
    _assert_has_offset(policy_screen.run_screen([])["generatedAt"])
