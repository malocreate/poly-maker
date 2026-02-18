"""Tests for the orderbook analysis module."""

import sys
import os

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot.orderbook import OrderbookAnalyzer, _safe_float


class TestSafeFloat:
    def test_valid_float(self):
        assert _safe_float("0.95") == 0.95

    def test_valid_int(self):
        assert _safe_float(10) == 10.0

    def test_none(self):
        assert _safe_float(None) == 0.0

    def test_invalid_string(self):
        assert _safe_float("abc") == 0.0

    def test_nan(self):
        assert _safe_float(float("nan")) == 0.0

    def test_custom_default(self):
        assert _safe_float(None, default=5.0) == 5.0


class TestOrderbookAnalyzer:
    def setup_method(self):
        self.analyzer = OrderbookAnalyzer()

    def test_analyze_basic_orderbook(self):
        orderbook = {
            "asks": [
                {"price": "0.92", "size": "100"},
                {"price": "0.93", "size": "50"},
                {"price": "0.95", "size": "30"},
            ],
            "bids": [
                {"price": "0.90", "size": "80"},
                {"price": "0.89", "size": "60"},
            ],
        }

        result = self.analyzer.analyze(orderbook, target_fill_usd=20.0)
        assert result is not None
        assert result["implied_probability"] == 0.92
        assert result["best_ask"] == 0.92
        assert result["best_bid"] == 0.90
        assert result["spread"] == pytest.approx(0.02)
        assert result["fillable_size"] > 0

    def test_analyze_empty_asks(self):
        orderbook = {"asks": [], "bids": [{"price": "0.90", "size": "100"}]}
        result = self.analyzer.analyze(orderbook)
        assert result is None

    def test_analyze_empty_bids(self):
        orderbook = {
            "asks": [{"price": "0.95", "size": "100"}],
            "bids": [],
        }
        result = self.analyzer.analyze(orderbook)
        assert result is not None
        assert result["best_bid"] == 0.0

    def test_analyze_no_asks_key(self):
        result = self.analyzer.analyze({})
        assert result is None

    def test_slippage_single_level_sufficient(self):
        """When a single ask level can fill the entire order, slippage should be 0."""
        orderbook = {
            "asks": [{"price": "0.90", "size": "100"}],
            "bids": [{"price": "0.88", "size": "50"}],
        }
        result = self.analyzer.analyze(orderbook, target_fill_usd=10.0)
        assert result is not None
        assert result["slippage"] == 0.0

    def test_slippage_multiple_levels(self):
        """When we walk multiple price levels, slippage should be positive."""
        orderbook = {
            "asks": [
                {"price": "0.90", "size": "5"},   # $4.50 available
                {"price": "0.95", "size": "100"},  # rest fills here
            ],
            "bids": [],
        }
        result = self.analyzer.analyze(orderbook, target_fill_usd=20.0)
        assert result is not None
        assert result["slippage"] > 0
        assert result["avg_fill_price"] > 0.90

    def test_slippage_thin_book(self):
        """When the book can't fill the full order, we should still get results."""
        orderbook = {
            "asks": [{"price": "0.95", "size": "5"}],  # Only $4.75 available
            "bids": [],
        }
        result = self.analyzer.analyze(orderbook, target_fill_usd=20.0)
        assert result is not None
        assert result["fillable_size"] == 5.0
        assert result["slippage"] == 0.0  # single level, no slippage

    def test_invalid_price_filtered(self):
        """Prices outside 0-1 range should be filtered out."""
        orderbook = {
            "asks": [
                {"price": "1.5", "size": "100"},   # Invalid
                {"price": "-0.1", "size": "100"},  # Invalid
                {"price": "0.90", "size": "50"},   # Valid
            ],
            "bids": [],
        }
        result = self.analyzer.analyze(orderbook, target_fill_usd=10.0)
        assert result is not None
        assert result["best_ask"] == 0.90

    def test_zero_size_filtered(self):
        orderbook = {
            "asks": [
                {"price": "0.90", "size": "0"},
                {"price": "0.92", "size": "10"},
            ],
            "bids": [],
        }
        result = self.analyzer.analyze(orderbook, target_fill_usd=10.0)
        assert result is not None
        assert result["best_ask"] == 0.92

    def test_depth_usd_calculation(self):
        orderbook = {
            "asks": [
                {"price": "0.90", "size": "10"},   # $9.00
                {"price": "0.95", "size": "20"},   # $19.00
            ],
            "bids": [],
        }
        result = self.analyzer.analyze(orderbook, target_fill_usd=50.0)
        assert result is not None
        assert result["depth_usd"] == pytest.approx(28.0, abs=0.01)

    def test_fill_simulation_exact_amount(self):
        """Test fill simulation when we exactly exhaust a level."""
        sorted_asks = [
            {"price": 0.50, "size": 20.0},   # $10.00
            {"price": 0.60, "size": 100.0},
        ]
        result = self.analyzer._simulate_fill(sorted_asks, target_usd=10.0)
        assert result["fillable_shares"] == pytest.approx(20.0)
        assert result["avg_price"] == pytest.approx(0.50)
        assert result["slippage"] == 0.0

    def test_fill_simulation_empty(self):
        result = self.analyzer._simulate_fill([], target_usd=10.0)
        assert result["fillable_shares"] == 0.0
        assert result["slippage"] == 1.0
