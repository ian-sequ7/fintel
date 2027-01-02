"""
What a held name returns when its price series ends early.

A dead name stays in its cohort. The two kinds and their treatment follow Shumway (1997), "The
delisting bias in CRSP data", Journal of Finance 52(1), 327-340, and Shumway and Warther (1999),
"The delisting bias in CRSP's Nasdaq data and its implications for the size effect", Journal of
Finance 54(6), 2361-2379:

- merger or acquisition: the position ends at the last price;
- performance-related: the position ends at the last price less PERFORMANCE_HAIRCUT.

Either way the proceeds earn the market's return for the rest of the window (backtest.outcomes).
A series can also end for vendor reasons, such as an unmapped ticker change; with none of the
signals below it is treated as a merger.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from backtest.outcomes import ended

PERFORMANCE_HAIRCUT = 0.30  # Shumway (1997)
MIN_PRICE = 1.0
FALL_DAYS, FALL = 60, -0.50
OFF_EXCHANGE = ("OTC", "PINK")
# classification paths; a name can meet several performance signals
Q_SUFFIX, OFF_MARKET, PENNY, COLLAPSE = "Q suffix", "OTC or PINK", "last price < $1", "fell over 50% in 60 days"
UNCLASSIFIED = "no signal, treated as merger or acquisition"
PATHS = (Q_SUFFIX, OFF_MARKET, PENNY, COLLAPSE, UNCLASSIFIED)


@dataclass(frozen=True)
class Delisting:
    performance: bool
    evidence: str
    last_date: str
    last_price: float
    paths: tuple[str, ...] = (UNCLASSIFIED,)

    @property
    def kind(self) -> str:
        return "performance" if self.performance else "merger or acquisition"

    def haircut(self, performance_haircut: float = PERFORMANCE_HAIRCUT) -> float:
        return performance_haircut if self.performance else 0.0


def classify(
    ticker: str, adj: pd.Series, close: pd.Series | None = None, symbol: str | None = None, exchange: str | None = None
) -> Delisting:
    """`symbol` and `exchange` are the last ones the name traded under, where known. `close` is the
    unadjusted price; without it the adjusted one is used for the price level."""
    adj = adj.dropna()
    close = adj if close is None or close.dropna().empty else close.dropna()
    last = float(close.iloc[-1])
    final = symbol or ticker
    signs: dict[str, str] = {}
    # a fifth-letter Q, or a Q the ticker did not have before (NDAQ is an ordinary ticker)
    if final.endswith("Q") and (len(final) == 5 or not ticker.endswith("Q")):
        signs[Q_SUFFIX] = f"symbol {final} carries a Q suffix"
    if exchange and exchange.upper().startswith(OFF_EXCHANGE):
        signs[OFF_MARKET] = f"moved to {exchange}"
    if last < MIN_PRICE:
        signs[PENNY] = f"last price below ${MIN_PRICE:g}"
    if len(adj) > FALL_DAYS and (fall := adj.iloc[-1] / adj.iloc[-1 - FALL_DAYS] - 1) < FALL:
        signs[COLLAPSE] = f"fell {-fall:.0%} over the last {FALL_DAYS} trading days"
    evidence = "; ".join(signs.values()) or "no performance signal (symbol, exchange, price, 60-day fall)"
    paths = tuple(signs) or (UNCLASSIFIED,)
    return Delisting(bool(signs), evidence, adj.index[-1].date().isoformat(), last, paths)


def find(px: dict[str, pd.DataFrame], market: str, companies: dict[str, dict]) -> dict[str, Delisting]:
    """Every name in `companies` whose series ends before the market's does."""
    out = {}
    index = px["adj"][market].dropna()
    for ticker, company in companies.items():
        if ticker not in px["adj"] or (adj := px["adj"][ticker].dropna()).empty or not ended(adj, index):
            continue
        close = px["close"][ticker] if ticker in px["close"] else None
        original = company.get("original_symbol", ticker)
        out[ticker] = classify(original, adj, close, company.get("final_symbol"), company.get("exchange"))
    return out


def path_counts(gone: dict[str, Delisting]) -> dict[str, int]:
    """Names per classification path, zeros included."""
    return {path: sum(path in d.paths for d in gone.values()) for path in PATHS}
