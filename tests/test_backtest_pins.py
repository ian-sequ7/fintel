import hashlib

from backtest import pins
from scripts import check_stage1_reproduction as check


def test_manifest_pins_names_and_contents(tmp_path):
    assert pins.manifest_sha256(tmp_path) is None and pins.sha256(tmp_path / "x.json") is None
    (tmp_path / "b.json").write_text("2")
    (tmp_path / "a.json").write_text("1")
    lines = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in (("a.json", b"1"), ("b.json", b"2")))
    first = pins.manifest_sha256(tmp_path)
    assert first == hashlib.sha256(lines.encode()).hexdigest()
    (tmp_path / "a.json").write_text("3")
    assert pins.manifest_sha256(tmp_path) != first


def test_reproduction_reports_any_changed_missing_or_new_value(tmp_path):
    reference = tmp_path / "ref"
    reference.write_text("aa  input prices/adj.csv\nbb  output report.md\n")
    expected = check.read_reference(reference)
    assert check.differences(expected, dict(expected)) == []
    assert check.differences(expected, {"output report.md": "cc", "output new.csv": "dd"}) == [
        "input prices/adj.csv", "output new.csv", "output report.md",
    ]  # fmt: skip
