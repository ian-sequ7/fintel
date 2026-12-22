"""Tests for domain.personal_checks with fake portfolios (no real holdings)."""

import random
from datetime import date, timedelta

import pytest

from domain.personal_checks import (
    FAIL,
    PASS,
    REASON_NEEDED,
    UNKNOWN,
    Candidate,
    correlation,
    d4_overlap,
    d4_peers,
    d5_sector_cap,
    g7_fit,
    parse_portfolio,
    returns_from_prices,
)


def portfolio(**kw):
    raw = {
        "total_value": 100_000,
        "single_stock_cap_pct": 15,
        "min_position_pct": 3,
        "holdings": [
            {"ticker": "AAA", "value": 12_000, "kind": "stock", "sector": "Technology"},
            {"ticker": "BBB", "value": 8_000, "kind": "stock", "sector": "Healthcare"},
            {"ticker": "FUNDA", "value": 50_000, "kind": "fund"},
            {"ticker": "FUNDB", "value": 10_000, "kind": "fund"},
        ],
        "themes": [{"name": "THEMEX", "tickers": ["AAA", "FUNDB"], "industries": ["Software - Infrastructure"]}],
    }
    raw.update(kw)
    return parse_portfolio(raw)


def series(seed, n=150, base=None):
    rnd = random.Random(seed)
    d0 = date(2024, 1, 1)
    return {d0 + timedelta(weeks=i): (base[i] if base else rnd.gauss(0, 0.03)) for i in range(n)}


# ---- parsing ---------------------------------------------------------------


def test_parse_rejects_bad_input():
    with pytest.raises(ValueError, match="total_value"):
        parse_portfolio({"total_value": 0, "single_stock_cap_pct": 15, "min_position_pct": 3})
    with pytest.raises(ValueError, match="needs a sector"):
        portfolio(holdings=[{"ticker": "X", "value": 1, "kind": "stock"}])
    with pytest.raises(ValueError, match="kind"):
        portfolio(holdings=[{"ticker": "X", "value": 1, "kind": "bond"}])


# ---- D4 --------------------------------------------------------------------


def test_correlation_math():
    a = series(1)
    assert correlation(a, a)[0] == pytest.approx(1.0)
    assert correlation(a, {k: -v for k, v in a.items()})[0] == pytest.approx(-1.0)
    assert correlation(a, {k: 1.0 for k in a})[0] is None  # zero variance
    assert correlation({date(2024, 1, 1): 1.0}, {date(2024, 1, 1): 1.0}) == (None, 1)


def test_returns_from_prices():
    r = returns_from_prices({date(2024, 1, 1): 100.0, date(2024, 1, 8): 110.0, date(2024, 1, 15): 99.0})
    assert r[date(2024, 1, 8)] == pytest.approx(0.10) and r[date(2024, 1, 15)] == pytest.approx(-0.10)


def test_d4_peers_are_stocks_and_theme_funds_not_broad_funds():
    assert d4_peers(portfolio(), "CCC") == ["AAA", "BBB", "FUNDB"]
    assert "AAA" not in d4_peers(portfolio(), "AAA")  # never compared with itself


def test_d4_reason_needed_names_holding_and_value():
    base = series(1)
    r = {"CCC": base, "AAA": {k: v + 0.0001 * i for i, (k, v) in enumerate(base.items())}, "BBB": series(2), "FUNDB": series(3)}
    out = d4_overlap(portfolio(), "CCC", r)
    assert out.result == REASON_NEEDED
    assert "AAA" in out.detail and "$12,000" in out.detail
    assert out.data["max_with"] == "AAA"


def test_d4_pass_when_uncorrelated():
    r = {"CCC": series(10), "AAA": series(11), "BBB": series(12), "FUNDB": series(13)}
    out = d4_overlap(portfolio(), "CCC", r)
    assert out.result == PASS and max(out.data["correlations"].values()) < 0.8


def test_d4_threshold_is_strictly_greater():
    base = series(1)
    r = {"CCC": base, "AAA": base, "BBB": series(2), "FUNDB": series(3)}
    assert d4_overlap(portfolio(correlation_limit=1.0), "CCC", r).result == PASS  # corr 1.0 is not > 1.0
    assert d4_overlap(portfolio(correlation_limit=0.99), "CCC", r).result == REASON_NEEDED


def test_d4_unknown_without_history_never_silent_pass():
    assert d4_overlap(portfolio(), "CCC", {}).result == UNKNOWN
    short = {"CCC": series(1, n=10), "AAA": series(2, n=10), "BBB": series(3, n=10), "FUNDB": series(4, n=10)}
    assert d4_overlap(portfolio(), "CCC", short).result == UNKNOWN
    partial = {"CCC": series(1), "AAA": series(2), "BBB": series(3)}  # FUNDB missing
    out = d4_overlap(portfolio(), "CCC", partial)
    assert out.result == UNKNOWN and "FUNDB" in out.detail


# ---- D5 --------------------------------------------------------------------


def two_in_tech():
    return portfolio(
        holdings=[
            {"ticker": "AAA", "value": 1, "kind": "stock", "sector": "Technology"},
            {"ticker": "BBB", "value": 1, "kind": "stock", "sector": "Technology"},
            {"ticker": "QQQ", "value": 1, "kind": "fund"},
        ]
    )


def test_d5_third_stock_in_sector_fails():
    out = d5_sector_cap(two_in_tech(), Candidate("CCC", "Technology"))
    assert out.result == FAIL and out.data["count_with_candidate"] == 3


def test_d5_exactly_two_including_candidate_passes():
    one = portfolio()  # one Technology stock held
    out = d5_sector_cap(one, Candidate("CCC", "Technology"))
    assert out.result == PASS and out.data["count_with_candidate"] == 2


def test_d5_other_sector_and_funds_not_counted():
    assert d5_sector_cap(two_in_tech(), Candidate("CCC", "Energy")).result == PASS
    assert d5_sector_cap(two_in_tech(), Candidate("CCC", "technology")).result == FAIL  # case-insensitive


def test_d5_candidate_already_held_not_double_counted():
    assert d5_sector_cap(two_in_tech(), Candidate("AAA", "Technology")).result == PASS


def test_d5_unknown_sector():
    assert d5_sector_cap(portfolio(), Candidate("CCC", None)).result == UNKNOWN


# ---- G7 --------------------------------------------------------------------


SLEEVE_12K = [
    {"ticker": "AAA", "value": 7_000, "kind": "stock", "sector": "Technology"},
    {"ticker": "BBB", "value": 5_000, "kind": "stock", "sector": "Healthcare"},
    {"ticker": "FUNDA", "value": 50_000, "kind": "fund"},
    {"ticker": "FUNDB", "value": 10_000, "kind": "fund"},
]


def test_g7_cap_is_for_the_whole_sleeve_not_one_stock():
    # 20k of stocks held across two names: each is under 15k, but the SLEEVE is over the 15k cap
    out = g7_fit(portfolio(themes=[]), Candidate("CCC", "Energy", "Oil"))
    assert out.result == FAIL and out.data["stocks_held_value"] == 20_000


def test_g7_fits_with_room():
    out = g7_fit(portfolio(themes=[], holdings=SLEEVE_12K[:1] + SLEEVE_12K[2:]), Candidate("CCC", "Energy", "Oil"))
    assert out.result == PASS
    assert out.data["room_usd"] == 8_000 and out.data["min_add"] == 3_000


def test_g7_cap_exactly_reached_is_allowed():
    # sleeve 12,000 + min 3,000 == cap 15,000
    out = g7_fit(portfolio(themes=[], holdings=SLEEVE_12K), Candidate("CCC", "Energy"))
    assert out.result == PASS and out.data["room_usd"] == 3_000


def test_g7_one_dollar_over_cap_fails_with_room_shown():
    h = [dict(SLEEVE_12K[0], value=7_001)] + SLEEVE_12K[1:]
    out = g7_fit(portfolio(themes=[], holdings=h), Candidate("CCC", "Energy"))
    assert out.result == FAIL and "room $2,999" in out.detail


def test_g7_over_cap_room_never_negative_in_text():
    p = portfolio(themes=[], holdings=[{"ticker": "AAA", "value": 20_000, "kind": "stock", "sector": "Technology"}])
    out = g7_fit(p, Candidate("AAA", "Technology"))
    assert out.result == FAIL and "room $0" in out.detail


def test_g7_theme_by_ticker_and_by_industry():
    by_ticker = g7_fit(portfolio(holdings=SLEEVE_12K), Candidate("FUNDB", "Technology"))
    assert by_ticker.result == FAIL and "THEMEX" in by_ticker.detail
    by_industry = g7_fit(portfolio(holdings=SLEEVE_12K), Candidate("CCC", "Technology", "software - infrastructure"))
    assert by_industry.result == FAIL and by_industry.data["themes"] == ["THEMEX"]
    assert g7_fit(portfolio(holdings=SLEEVE_12K), Candidate("CCC", "Technology", "Software - Application")).result == PASS


def test_g7_no_guessing_without_industry_mapping():
    p = portfolio(themes=[{"name": "THEMEX", "tickers": ["AAA"]}], holdings=SLEEVE_12K)
    assert g7_fit(p, Candidate("CCC", "Technology", "Software - Infrastructure")).result == PASS