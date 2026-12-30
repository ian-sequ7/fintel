"""Data adapters.

Names are imported lazily (PEP 562): `from adapters import sec_facts` used to import every
adapter (Yahoo, Reddit, Finviz, Congress scrapers...) as a side effect, so an import-time error
in an unused scraper could break the CI pipeline. `from adapters import YahooAdapter` still works.
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY = {
    "BaseAdapter": ".base",
    "YahooAdapter": ".yahoo",
    "FredAdapter": ".fred",
    "RedditAdapter": ".reddit",
    "RssAdapter": ".rss",
    "CongressAdapter": ".congress",
    "SECAdapter": ".sec",
    "FinnhubAdapter": ".finnhub",
    "FinvizAdapter": ".finviz",
    "PersistentCache": ".cache",
    "get_cache": ".cache",
    "Index": ".universe",
    "UniverseProvider": ".universe",
    "StockInfo": ".universe",
    "get_universe_provider": ".universe",
    "get_all_tickers": ".universe",
    "get_sp500_tickers": ".universe",
    "get_dow_tickers": ".universe",
    "get_nasdaq100_tickers": ".universe",
    "get_sector_for_ticker": ".universe",
    "get_index_membership": ".universe",
}

__all__ = list(_LAZY)


def __getattr__(name: str) -> Any:
    mod = _LAZY.get(name)
    if mod is None:
        raise AttributeError(f"module 'adapters' has no attribute {name!r}")
    value = getattr(importlib.import_module(mod, __name__), name)
    globals()[name] = value
    return value
