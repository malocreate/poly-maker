"""Tests for the market scanner module."""

import sys
import os
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

import pytest

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot.scanner import MarketScanner, _sanitize_string, _sanitize_float


class TestSanitization:
    def test_sanitize_string_normal(self):
        assert _sanitize_string("hello") == "hello"

    def test_sanitize_string_truncation(self):
        result = _sanitize_string("a" * 1000, max_length=10)
        assert len(result) == 10

    def test_sanitize_string_non_string(self):
        result = _sanitize_string(12345)
        assert result == "12345"

    def test_sanitize_string_none(self):
        result = _sanitize_string(None)
        assert result == "None"

    def test_sanitize_float_valid(self):
        assert _sanitize_float("0.95") == 0.95

    def test_sanitize_float_invalid(self):
        assert _sanitize_float("not_a_number") == 0.0

    def test_sanitize_float_none(self):
        assert _sanitize_float(None) == 0.0

    def test_sanitize_float_nan(self):
        assert _sanitize_float(float("nan")) == 0.0


class TestMarketScanner:
    def setup_method(self):
        self.scanner = MarketScanner(probability_threshold=0.85)

    def test_filter_same_day_markets(self):
        today = datetime.now(timezone.utc)
        tomorrow = today + timedelta(days=1)

        markets = [
            {"question": "Today market", "endDate": today.isoformat()},
            {"question": "Tomorrow market", "endDate": tomorrow.isoformat()},
            {"question": "No date market"},
        ]

        result = self.scanner.filter_same_day_markets(markets)
        assert len(result) == 1
        assert result[0]["question"] == "Today market"

    def test_filter_same_day_markets_iso_z_format(self):
        today = datetime.now(timezone.utc)
        markets = [
            {"question": "Z format", "endDate": today.strftime("%Y-%m-%dT%H:%M:%SZ")},
        ]
        result = self.scanner.filter_same_day_markets(markets)
        assert len(result) == 1

    def test_filter_same_day_empty(self):
        result = self.scanner.filter_same_day_markets([])
        assert result == []

    def test_filter_same_day_invalid_dates(self):
        markets = [
            {"question": "Bad date", "endDate": "not-a-date"},
            {"question": "Empty date", "endDate": ""},
        ]
        result = self.scanner.filter_same_day_markets(markets)
        assert result == []

    @patch("bot.scanner._rate_limited_get")
    def test_fetch_active_markets(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = [
            {"question": "Market 1", "conditionId": "0x123"},
            {"question": "Market 2", "conditionId": "0x456"},
        ]
        mock_get.return_value = mock_resp

        result = self.scanner.fetch_active_markets()
        assert len(result) == 2

    @patch("bot.scanner._rate_limited_get")
    def test_fetch_active_markets_error(self, mock_get):
        mock_get.side_effect = Exception("Network error")
        result = self.scanner.fetch_active_markets()
        assert result == []

    def test_analyze_market_no_tokens(self):
        market = {"question": "No tokens", "conditionId": "0x123"}
        result = self.scanner.analyze_market(market)
        assert result is None

    @patch.object(MarketScanner, "fetch_active_markets")
    @patch.object(MarketScanner, "filter_same_day_markets")
    @patch.object(MarketScanner, "analyze_market")
    def test_scan_integration(self, mock_analyze, mock_filter, mock_fetch):
        mock_fetch.return_value = [{"question": "Test"}]
        mock_filter.return_value = [{"question": "Test"}]
        mock_analyze.return_value = {
            "question": "Test",
            "probability": 0.92,
            "recommended_side": "YES",
            "estimated_profit": 1.50,
        }

        results = self.scanner.scan()
        assert len(results) == 1
        assert results[0]["probability"] == 0.92
