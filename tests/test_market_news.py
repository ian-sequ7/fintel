"""Market news routing: RSS items are never dropped; per-ticker news stays company news."""

from datetime import datetime

from adapters.rss import RSS_FEEDS
from domain.news import (
    NewsCategory,
    NewsPriority,
    RawNewsItem,
    ScoredNewsItem,
    aggregate_news,
)
from orchestration.pipeline import MAX_MARKET_NEWS, split_market_company_news

NOW = datetime(2026, 12, 21, 12, 0)


def _scored(title, category, tickers=(), source="rss"):
    return ScoredNewsItem(
        title=title,
        source=source,
        published=NOW,
        relevance_score=0.5,
        source_credibility=0.5,
        recency_score=0.5,
        keyword_score=0.5,
        category=category,
        priority=NewsPriority.MEDIUM,
        tickers_mentioned=list(tickers),
    )


def test_dead_yahoo_rss_feed_removed():
    assert "yahoo_finance" not in RSS_FEEDS
    assert len(RSS_FEEDS) == 7


def test_unknown_rss_item_becomes_market_news():
    item = _scored("Korea turns to CEO to fix stock market", NewsCategory.UNKNOWN)
    market, company = split_market_company_news([item], {item.title})
    assert market == [item]
    assert company == []


def test_untickered_rss_sector_item_becomes_market_news():
    item = _scored("Asian tech stocks may decline", NewsCategory.SECTOR)
    market, company = split_market_company_news([item], {item.title})
    assert market == [item]
    assert company == []


def test_ticker_tagged_rss_sector_item_stays_company_news():
    item = _scored("AAPL supplier warns", NewsCategory.SECTOR, tickers=["AAPL"])
    market, company = split_market_company_news([item], {item.title})
    assert market == []
    assert company == [item]


def test_non_rss_items_keep_category_routing():
    unknown = _scored("Yahoo unknown", NewsCategory.UNKNOWN, source="Yahoo")
    sector = _scored("Yahoo sector", NewsCategory.SECTOR, source="Yahoo")
    company_item = _scored("MSFT earnings", NewsCategory.COMPANY, ["MSFT"], "Yahoo")
    market, company = split_market_company_news([unknown, sector, company_item], set())
    assert market == []
    assert company == [sector, company_item]


def test_market_news_capped():
    items = [_scored(f"Headline {i}", NewsCategory.UNKNOWN) for i in range(80)]
    market, _ = split_market_company_news(items, {i.title for i in items})
    assert len(market) == MAX_MARKET_NEWS


def test_duplicates_across_feeds_removed():
    title = "Fed holds rates steady as inflation cools, markets rally"
    raw = [
        RawNewsItem(title=title, source="cnbc", published=NOW),
        RawNewsItem(title=title, source="marketwatch", published=NOW),
    ]
    scored = aggregate_news(raw, now=NOW)
    assert len(scored) == 1
    market, _ = split_market_company_news(scored, {title})
    assert len(market) == 1
