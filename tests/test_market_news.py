"""Market news: RSS feed list and cross-feed de-duplication."""

from datetime import datetime

from adapters.rss import RSS_FEEDS
from domain.news import (
    RawNewsItem,
    aggregate_news,
)

NOW = datetime(2026, 12, 21, 12, 0)


def test_dead_yahoo_rss_feed_removed():
    assert "yahoo_finance" not in RSS_FEEDS
    assert len(RSS_FEEDS) == 7


def test_duplicates_across_feeds_removed():
    title = "Powell says Fed will hold interest rates steady"
    raw = [
        RawNewsItem(title=title, source="cnbc", published=NOW),
        RawNewsItem(title=title, source="marketwatch", published=NOW),
    ]
    scored = aggregate_news(raw, now=NOW)
    assert len(scored) == 1
