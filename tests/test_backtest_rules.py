import datetime as dt
import io
import zipfile

import pytest

from backtest import rules
from domain.policy_screen import FAIL, PASS, UNKNOWN
from scripts import fetch_companyfacts_bulk as bulk
from scripts.fetch_companyfacts_bulk import extract


def _quarters(values, first_year=2015, tag="Revenues"):
    spans = [("01-01", "03-31"), ("04-01", "06-30"), ("07-01", "09-30"), ("10-01", "12-31")]
    rows = []
    for i, v in enumerate(values):
        y, (s, e) = first_year + i // 4, spans[i % 4]
        rows.append({"start": f"{y}-{s}", "end": f"{y}-{e}", "val": v, "filed": f"{y}-12-31"})
    return {tag: {"units": {"USD": rows}}}


def test_ttm_growth_compares_two_full_years():
    gaap = _quarters([100] * 4 + [110] * 4)
    assert round(rules.ttm_revenue_growth(gaap, "2016-12-31"), 4) == 0.10
    assert rules.ttm_revenue_growth(_quarters([100] * 6), "2016-06-30") is None


def _shares(by_year):
    rows = [
        {"start": f"{y}-01-01", "end": f"{y}-12-31", "val": v, "filed": f"{y + 1}-02-01", "form": "10-K"}
        for y, v in by_year.items()
    ]
    return {"WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": rows}}}


def test_share_cagr_adjusts_real_splits_and_ignores_spinoff_ratios():
    gaap = _shares({2013: 100, 2016: 200})
    as_of = dt.date(2017, 12, 31)
    assert round(rules.share_cagr_3y(gaap, as_of, [("2015-06-01", 2.0)]), 6) == 0
    assert round(rules.share_cagr_3y(gaap, as_of, [("2015-06-01", 1.281)]), 4) == round(2 ** (1 / 3) - 1, 4)
    assert rules.share_cagr_3y(gaap, dt.date(2020, 12, 31), []) is None  # latest year too old
    assert rules.share_cagr_3y(_shares({2015: 100, 2016: 100}), as_of, []) is None


def test_all_of_is_three_valued():
    assert rules.all_of(PASS, PASS) == PASS
    assert rules.all_of(UNKNOWN, FAIL) == FAIL
    assert rules.all_of(PASS, UNKNOWN) == UNKNOWN
    assert rules.all_of(PASS, "N/A") == UNKNOWN


def test_current_composite_skips_not_applicable_optional_gates():
    bank = _row(None, None) | {"G3_cur": "N/A", "G5": "N/A"}
    assert rules.current_composite(bank) == PASS
    assert rules.current_composite(bank | {"G1_cur": FAIL}) == FAIL
    assert rules.current_composite(_row(0.1, 0.1) | {"G3_cur": FAIL}) == FAIL
    assert rules.current_composite(_row(0.1, 0.1) | {"G5": UNKNOWN}) == UNKNOWN


def test_real_splits_admits_stock_dividend_not_spinoff():
    assert [r for _, r in rules.real_splits([("a", 1.998), ("b", 1.281), ("c", 0.125), ("d", 1.057)])] == [1.998, 0.125]


def _row(y, gp, floors=PASS):
    base = {k: PASS for k in ("D1", "D2_10y", "D2_5y", "D3", "G1_cur", "G2_cur", "G2_alt", "G3_cur", "G5")}
    return base | {"fin": False, "fcf_sbc_yield": y, "gp_assets": gp, "D2_5y": floors}


def test_cross_section_terciles_and_top_third():
    rows = [_row(0.01 * i, 0.1 * i) for i in range(1, 7)] + [_row(0.5, 1.0, floors=FAIL), _row(None, 0.2)]
    rules.add_cross_sectional(rows)
    assert [r["composite_new"] for r in rows] == [FAIL] * 4 + [PASS] * 2 + [FAIL, UNKNOWN]
    assert rows[0]["G4_tercile"] == FAIL and rows[6]["G4_tercile"] == PASS and rows[3]["G4_tercile"] == rules.MID
    assert rows[7]["G4_tercile"] == UNKNOWN


def test_evaluate_without_fundamentals_is_unknown_not_pass():
    prices = [(dt.datetime(2000 + i, 1, 3), 10.0) for i in range(18)]
    from domain.policy_screen import load_config

    out = rules.evaluate("X", {"facts": {}}, 1, dt.date(2017, 12, 31), prices, 2e10, [], None, load_config())
    assert (out["D1"], out["D2_10y"], out["D3"]) == (PASS, PASS, PASS)
    assert {out[k] for k in ("G1_cur", "G1_alt", "G2_cur", "G2_alt", "G3_cur", "G3_alt", "G5", "G4_yield4")} == {UNKNOWN}


@pytest.mark.parametrize("body,length", [(b"short", "999"), (b"not a zip", "9")])
def test_bulk_download_rejects_bad_payload(tmp_path, monkeypatch, body, length):
    response = io.BytesIO(body)
    response.headers = {"Content-Length": length}
    monkeypatch.setattr(bulk.sf, "_contact", lambda: "test test@example.com")
    monkeypatch.setattr(bulk.urllib.request, "urlopen", lambda *a, **k: response)
    with pytest.raises(SystemExit):
        bulk.download(tmp_path / "c.zip")
    assert list(tmp_path.iterdir()) == []


def test_bulk_extract_keeps_only_universe_ciks(tmp_path):
    z = tmp_path / "companyfacts.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("CIK0000000001.json", "{}")
        f.writestr("CIK0000000002.json", "{}")
    assert extract(z, {1, 3}, tmp_path / "out") == (1, 1)
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["CIK0000000001.json"]
