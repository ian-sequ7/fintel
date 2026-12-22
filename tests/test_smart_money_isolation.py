"""Smart money data is context only (IPS rule 12): it must never feed verdict, reason or rank."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCORING = ["domain/policy_screen.py", "domain/longterm_rank.py", "orchestration/policy_screen.py",
           "orchestration/longterm_rank.py", "domain/personal_checks.py"]


def test_scoring_modules_never_import_smart_money():
    for rel in SCORING:
        tree = ast.parse((ROOT / rel).read_text())
        mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        bad = {m for m in mods if "smart_money" in m or "sec_13f" in m or "sec_nport" in m or "openfigi" in m}
        assert not bad, f"{rel} imports {bad}"


def test_scoring_modules_never_read_smart_money_keys():
    for rel in SCORING:
        text = (ROOT / rel).read_text()
        for key in ("smartMoneyV2", "smartMoney", "byTicker", "hedgeFunds"):
            assert key not in text, f"{rel} references {key}"


def test_smart_money_built_after_policy_screen():
    src = (ROOT / "scripts/generate_frontend_data.py").read_text()
    assert src.index("build_policy_screen(") < src.index("build_smart_money_v2(")


def test_sec_outage_trips_circuit_breaker(monkeypatch):
    import orchestration.smart_money_v2 as sm

    calls = []

    def down(cik):
        calls.append(cik)
        raise RuntimeError("SEC down")

    monkeypatch.setattr(sm.sec_13f_v2, "fetch_snapshots", down)
    monkeypatch.setattr(sm, "_build_congress", lambda cfg, errors: (None, None, "n/a"))
    out = sm.build_smart_money_v2()
    assert len(calls) == sm.MAX_CONSECUTIVE_FAILURES  # stops early instead of trying all 9
    assert out["funds"] == [] and any("skipped" in e for e in out["errors"])
