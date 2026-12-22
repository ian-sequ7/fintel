"""Tests for orchestration.detail_selection. Synthetic fixtures only."""

from orchestration.detail_selection import select_detail_tickers


def _row(ticker, verdict="PASS", rank=None):
    row = {"ticker": ticker, "verdict": verdict}
    if rank is not None:
        row["rank"] = rank
    return row


def test_union_dedup_and_order():
    rows = [_row("BBB", rank=2), _row("AAA", rank=1), _row("CCC", "FAIL"), _row("DDD", "INCOMPLETE")]
    out = select_detail_tickers(["PICK", "AAA"], rows, ["WL", "PICK", "BBB"])
    assert out == ["PICK", "AAA", "BBB", "WL"]


def test_only_pass_rows_included():
    rows = [_row("F1", "FAIL"), _row("I1", "INCOMPLETE"), _row("P1")]
    assert select_detail_tickers([], rows, []) == ["P1"]


def test_unranked_pass_rows_sorted_after_ranked():
    rows = [_row("ZZZ"), _row("YYY", rank=5), _row("XXX")]
    assert select_detail_tickers([], rows, []) == ["YYY", "XXX", "ZZZ"]


def test_cap_keeps_picks_then_pass_then_watchlist():
    picks = [f"P{i}" for i in range(5)]
    rows = [_row(f"R{i}", rank=i + 1) for i in range(10)]
    out = select_detail_tickers(picks, rows, ["W1"], cap=8)
    assert out == [*picks, "R0", "R1", "R2"]
    assert "W1" not in out


def test_empty_and_missing_tickers():
    assert select_detail_tickers([], [], []) == []
    assert select_detail_tickers([""], [{"verdict": "PASS"}], [""]) == []
