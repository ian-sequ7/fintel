"""Tests for insider-trading context classification. Fixture transactions only."""

from datetime import date

from domain.insider_context import insider_summary
from orchestration.insider_context import attach_context, build_context

AS_OF = date(2026, 12, 21)


def txn(code, shares=100, price=10.0, day="2026-12-01"):
    return {
        "transaction_code": code,
        "shares_change": shares,
        "transaction_price": price,
        "transaction_date": day,
        "insider_name": "X",
    }


def test_only_code_p_counts_as_a_buy():
    rows = [txn("P"), txn("F"), txn("S"), txn("M"), txn("A"), txn("G"), txn("")]
    s = insider_summary(rows, AS_OF)
    assert s["insiderBuys90d"] == 1
    assert s["insiderSellsS90d"] == 1


def test_buy_value_is_shares_times_price():
    s = insider_summary([txn("P", 100, 10.0), txn("P", 50, 20.0)], AS_OF)
    assert s["insiderBuys90d"] == 2
    assert s["insiderBuyValue90d"] == 2000.0


def test_buy_without_price_counts_but_has_no_value():
    s = insider_summary([txn("P", 100, None)], AS_OF)
    assert s["insiderBuys90d"] == 1 and s["insiderBuyValue90d"] is None
    mixed = insider_summary([txn("P", 100, None), txn("P", 10, 5.0)], AS_OF)
    assert mixed["insiderBuys90d"] == 2 and mixed["insiderBuyValue90d"] == 50.0


def test_no_buys_is_zero_not_null():
    s = insider_summary([txn("S"), txn("F")], AS_OF)
    assert s == {"insiderBuys90d": 0, "insiderBuyValue90d": 0.0, "insiderSellsS90d": 1}


def test_window_edges_and_bad_dates():
    rows = [
        txn("P", day="2026-09-22"),  # exactly 90 days back: in
        txn("P", day="2026-09-21"),  # 91 days back: out
        txn("P", day="2027-01-05"),  # future: out
        txn("P", day=""),
        txn("P", day="not-a-date"),
    ]
    assert insider_summary(rows, AS_OF)["insiderBuys90d"] == 1


def test_lowercase_code_is_normalised():
    assert insider_summary([txn("p")], AS_OF)["insiderBuys90d"] == 1


def test_fetch_failure_becomes_null_not_exception():
    def boom(t, d):
        raise RuntimeError("429")

    ctx = build_context("AAA", AS_OF, fetch=boom)
    assert ctx["insiderBuys90d"] is None and "429" in ctx["error"]
    assert ctx["source"] and ctx["asOf"] == "2026-12-21"


def test_attach_only_pass_and_incomplete_and_never_touches_verdict():
    rows = [
        {"ticker": "A", "verdict": "PASS"},
        {"ticker": "B", "verdict": "INCOMPLETE"},
        {"ticker": "C", "verdict": "FAIL"},
    ]
    seen = []

    def fetch(t, d):
        seen.append(t)
        return [txn("P")]

    attach_context(rows, fetch=fetch, as_of=AS_OF, pace=0)
    assert seen == ["A", "B"]
    assert rows[0]["context"]["insiderBuys90d"] == 1 and "context" not in rows[2]
    assert [r["verdict"] for r in rows] == ["PASS", "INCOMPLETE", "FAIL"]
