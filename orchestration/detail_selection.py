"""Choose which tickers get a detail record (365d history, fundamentals, indicators)."""

DETAIL_CAP = 60


def select_detail_tickers(
    pick_tickers: list[str],
    policy_rows: list[dict],
    watchlist: list[str],
    cap: int = DETAIL_CAP,
) -> list[str]:
    """Picks first, then policy-screen PASS rows (best rank first), then the watchlist.

    Order-preserving dedup, truncated at `cap`. Picks are never dropped before PASS rows
    unless there are more picks than the cap.
    """
    passes = sorted(
        (r for r in policy_rows if r.get("verdict") == "PASS" and r.get("ticker")),
        key=lambda r: (r.get("rank") is None, r.get("rank") or 0, r["ticker"]),
    )
    ordered = [*pick_tickers, *(r["ticker"] for r in passes), *watchlist]
    return list(dict.fromkeys(t for t in ordered if t))[:cap]
