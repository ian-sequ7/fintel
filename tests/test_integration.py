"""
Integration tests for fintel adapters, errors and configuration.

Adapters are mocked to avoid external API calls.
"""

import pytest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch, MagicMock

from domain import Observation, Category
from ports import FetchError, RateLimitError, DataError, ValidationError, ErrorCode
from adapters import YahooAdapter, FredAdapter, RedditAdapter, RssAdapter


# ============================================================================
# Fixtures
# ============================================================================

@pytest.fixture
def mock_price_observation():
    """Create a mock price observation."""
    return Observation(
        source="yahoo",
        timestamp=datetime.now(),
        category=Category.PRICE,
        ticker="AAPL",
        data={
            "price": 250.00,
            "previous_close": 245.00,
            "change": 5.00,
            "change_percent": 2.04,
            "volume": 50000000,
            "market_cap": 3000000000000,
        },
        reliability=0.9,
    )


@pytest.fixture
def mock_fundamental_observation():
    """Create a mock fundamental observation."""
    return Observation(
        source="yahoo",
        timestamp=datetime.now(),
        category=Category.FUNDAMENTAL,
        ticker="AAPL",
        data={
            "pe_trailing": 28.5,
            "pe_forward": 25.0,
            "peg_ratio": 1.2,
            "price_to_book": 45.0,
            "revenue_growth": 0.08,
            "profit_margin": 0.26,
            "recommendation": "hold",
            "sector": "Technology",
            "industry": "Consumer Electronics",
            "roe": 0.45,
            "analyst_rating": 2.0,
            "fifty_day_average": 245.0,
            "average_volume": 50000000,
        },
        reliability=0.9,
    )


@pytest.fixture
def mock_macro_observations():
    """Create mock macro observations."""
    return [
        Observation(
            source="fred",
            timestamp=datetime.now(),
            category=Category.MACRO,
            ticker=None,
            data={
                "series_id": "UNRATE",
                "name": "Unemployment Rate",
                "value": 4.2,
                "unit": "%",
            },
            reliability=0.95,
        ),
        Observation(
            source="fred",
            timestamp=datetime.now(),
            category=Category.MACRO,
            ticker=None,
            data={
                "series_id": "FEDFUNDS",
                "name": "Federal Funds Rate",
                "value": 5.25,
                "unit": "%",
            },
            reliability=0.95,
        ),
    ]


@pytest.fixture
def mock_news_observations():
    """Create mock news observations."""
    return [
        Observation(
            source="rss",
            timestamp=datetime.now(),
            category=Category.NEWS,
            ticker=None,
            data={
                "title": "Fed signals rate cuts ahead",
                "url": "https://example.com/1",
                "source": "Reuters",
                "description": "Federal Reserve hints at policy changes",
            },
            reliability=0.85,
        ),
    ]


# ============================================================================
# Adapter Tests
# ============================================================================

class TestYahooAdapter:
    """Tests for Yahoo Finance adapter."""

    def test_validate_ticker_valid(self):
        """Valid tickers should be normalized to uppercase."""
        adapter = YahooAdapter()
        assert adapter._validate_ticker("aapl") == "AAPL"
        assert adapter._validate_ticker("BRK-B") == "BRK-B"
        assert adapter._validate_ticker("BRK.B") == "BRK.B"

    def test_validate_ticker_invalid(self):
        """Invalid tickers should raise ValidationError."""
        adapter = YahooAdapter()

        with pytest.raises(ValidationError) as exc_info:
            adapter._validate_ticker("")
        assert exc_info.value.code == ErrorCode.VALIDATION_TICKER

        with pytest.raises(ValidationError):
            adapter._validate_ticker("TOOLONGTICKERHERE")

    def test_fetch_requires_ticker(self):
        """Fetch without ticker should raise FetchError wrapping ValidationError."""
        adapter = YahooAdapter()

        with pytest.raises(FetchError) as exc_info:
            adapter.fetch(data_type="price")
        # The wrapped error message should mention ticker
        assert "ticker" in str(exc_info.value)

    def test_fetch_invalid_data_type(self):
        """Invalid data_type should raise FetchError wrapping ValidationError."""
        adapter = YahooAdapter()

        with pytest.raises(FetchError) as exc_info:
            adapter.fetch(ticker="AAPL", data_type="invalid")
        # The wrapped error message should mention data_type
        assert "data_type" in str(exc_info.value)


class TestErrorTypes:
    """Tests for error type functionality."""

    def test_fetch_error_from_http_error(self):
        """FetchError should categorize HTTP errors correctly."""
        # 404 error
        error = FetchError.from_http_error("yahoo", 404, "https://api.example.com")
        assert error.code == ErrorCode.HTTP_NOT_FOUND
        assert error.status_code == 404

        # 401 error
        error = FetchError.from_http_error("yahoo", 401)
        assert error.code == ErrorCode.HTTP_UNAUTHORIZED

        # 500 error
        error = FetchError.from_http_error("yahoo", 500)
        assert error.code == ErrorCode.HTTP_SERVER_ERROR

    def test_rate_limit_error(self):
        """RateLimitError should be raised for 429."""
        with pytest.raises(RateLimitError):
            FetchError.from_http_error("yahoo", 429)

    def test_data_error_helpers(self):
        """DataError class methods should create correct errors."""
        # Missing field
        error = DataError.missing("yahoo", "price")
        assert error.code == ErrorCode.DATA_MISSING
        assert "price" in error.message

        # Empty data
        error = DataError.empty("yahoo", "No results")
        assert error.code == ErrorCode.DATA_EMPTY

        # Stale data
        error = DataError.stale(
            "yahoo",
            age=timedelta(hours=5),
            max_age=timedelta(hours=1),
        )
        assert error.code == ErrorCode.DATA_STALE

    def test_error_to_dict(self):
        """Errors should serialize to dict properly."""
        error = FetchError(
            source="yahoo",
            reason="Test error",
            url="https://example.com",
        )
        d = error.to_dict()

        assert "code" in d
        assert "message" in d
        assert "source" in d
        assert "timestamp" in d
        assert d["source"] == "yahoo"


class TestConfiguration:
    """Tests for configuration system."""

    def test_config_loads_defaults(self):
        """Config should load with sensible defaults."""
        from config import get_config

        config = get_config()
        assert len(config.watchlist) > 0
        assert config.http.timeout_seconds > 0
        assert config.thresholds.valuation.pe_low < config.thresholds.valuation.pe_high

    def test_config_validation(self):
        """Invalid config should raise validation error."""
        from config.schema import ValuationThresholdsConfig
        from pydantic import ValidationError as PydanticValidationError

        # pe_high must be > pe_low
        with pytest.raises(PydanticValidationError):
            ValuationThresholdsConfig(pe_low=30.0, pe_high=15.0)

    def test_settings_backward_compat(self):
        """Settings should maintain backward compatibility."""
        from config import get_settings

        settings = get_settings()
        assert hasattr(settings, "watchlist")
        assert hasattr(settings, "cache_ttl")
        assert hasattr(settings, "rate_limits")
        assert hasattr(settings, "request_timeout")


# ============================================================================
# Error Handling Tests
# ============================================================================

class TestErrorHandling:
    """Tests for error handling throughout the system."""

    def test_adapter_error_has_context(self):
        """Adapter errors should include context for debugging."""
        error = FetchError(
            source="yahoo",
            reason="API timeout",
            url="https://api.yahoo.com/v1/quote",
        )

        assert error.source == "yahoo"
        assert "url" in error.context
        assert error.code is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
