"""
Market Scanner Module

Uses the Gamma API for market discovery and metadata.
Uses the CLOB API for orderbook data.
Filters for same-day markets with high implied probability.
"""

import logging
import time
from datetime import datetime, timezone
from typing import Any

import requests

from config import (
    GAMMA_API_URL,
    CLOB_API_URL,
    DEFAULT_PROBABILITY_THRESHOLD,
    MAX_SLIPPAGE,
    MAX_BET_SIZE,
)
from bot.orderbook import OrderbookAnalyzer

logger = logging.getLogger("skim-bot.scanner")

# Allowed outbound hosts (security constraint)
_ALLOWED_HOSTS = {
    "gamma-api.polymarket.com",
    "clob.polymarket.com",
}

# Rate limiting
_MIN_REQUEST_INTERVAL = 0.2  # 200ms between requests
_last_request_time = 0.0
_MAX_RETRIES = 3
_BACKOFF_BASE = 2


def _rate_limited_get(url: str, params: dict | None = None, timeout: int = 15) -> requests.Response:
    """Make a rate-limited GET request with exponential backoff retries."""
    global _last_request_time

    # Validate URL host
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.hostname not in _ALLOWED_HOSTS:
        raise ValueError(f"Request to disallowed host: {parsed.hostname}")

    elapsed = time.monotonic() - _last_request_time
    if elapsed < _MIN_REQUEST_INTERVAL:
        time.sleep(_MIN_REQUEST_INTERVAL - elapsed)

    last_exc = None
    for attempt in range(_MAX_RETRIES):
        try:
            _last_request_time = time.monotonic()
            resp = requests.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            last_exc = e
            if attempt < _MAX_RETRIES - 1:
                wait = _BACKOFF_BASE ** (attempt + 1)
                logger.warning("Request to %s failed (attempt %d): %s. Retrying in %ds", url, attempt + 1, e, wait)
                time.sleep(wait)
    raise last_exc  # type: ignore[misc]


def _sanitize_string(value: Any, max_length: int = 500) -> str:
    """Sanitize a string value from API response."""
    if not isinstance(value, str):
        return str(value)[:max_length]
    return value[:max_length]


def _sanitize_float(value: Any, default: float = 0.0) -> float:
    """Safely convert a value to float."""
    try:
        result = float(value)
        if not (result == result):  # NaN check
            return default
        return result
    except (ValueError, TypeError):
        return default


class MarketScanner:
    """Scans Polymarket for same-day markets with high implied probability."""

    def __init__(self, probability_threshold: float = DEFAULT_PROBABILITY_THRESHOLD):
        self.probability_threshold = probability_threshold
        self.orderbook_analyzer = OrderbookAnalyzer()
        logger.info("MarketScanner initialized (threshold=%.0f%%)", probability_threshold * 100)

    def fetch_active_markets(self) -> list[dict]:
        """Fetch all active markets from the Gamma API."""
        all_markets = []
        offset = 0
        limit = 100

        while True:
            params = {
                "active": "true",
                "closed": "false",
                "archived": "false",
                "limit": limit,
                "offset": offset,
            }
            try:
                resp = _rate_limited_get(f"{GAMMA_API_URL}/markets", params=params)
                batch = resp.json()
            except Exception:
                logger.exception("Failed to fetch markets at offset %d", offset)
                break

            if not isinstance(batch, list):
                logger.error("Unexpected Gamma API response type: %s", type(batch).__name__)
                break

            all_markets.extend(batch)
            if len(batch) < limit:
                break
            offset += limit

        logger.info("Fetched %d active markets from Gamma API", len(all_markets))
        return all_markets

    def filter_same_day_markets(self, markets: list[dict]) -> list[dict]:
        """Filter markets that resolve today (UTC)."""
        today = datetime.now(timezone.utc).date()
        same_day = []

        for market in markets:
            end_date_str = market.get("endDate") or market.get("end_date_iso") or ""
            if not end_date_str:
                continue

            try:
                # Gamma API returns ISO format dates
                end_date = datetime.fromisoformat(end_date_str.replace("Z", "+00:00"))
                if end_date.date() == today:
                    same_day.append(market)
            except (ValueError, TypeError):
                continue

        logger.info("Found %d markets resolving today", len(same_day))
        return same_day

    def analyze_market(self, market: dict) -> dict | None:
        """
        Analyze a single market for skim opportunity.
        Returns analysis dict if market qualifies, None otherwise.
        """
        condition_id = market.get("conditionId") or market.get("condition_id")
        question = _sanitize_string(market.get("question", "Unknown"))

        # Get token IDs for YES/NO outcomes
        tokens = market.get("tokens") or market.get("clobTokenIds")
        if not tokens:
            # Try parsing from stringified JSON
            import json
            raw = market.get("clobTokenIds", "")
            if isinstance(raw, str) and raw:
                try:
                    tokens = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    return None
            else:
                return None

        # Handle token format — could be list of dicts or list of strings
        token_ids = []
        if tokens and isinstance(tokens[0], dict):
            for t in tokens:
                token_ids.append(t.get("token_id", ""))
        elif tokens and isinstance(tokens[0], str):
            token_ids = list(tokens)
        else:
            return None

        if len(token_ids) < 2:
            return None

        yes_token = token_ids[0]
        no_token = token_ids[1]

        # Fetch orderbook data from CLOB API
        try:
            yes_book = self.orderbook_analyzer.fetch_orderbook(yes_token)
            no_book = self.orderbook_analyzer.fetch_orderbook(no_token)
        except Exception:
            logger.warning("Failed to fetch orderbook for market: %s", question)
            return None

        if not yes_book or not no_book:
            return None

        # Calculate implied probabilities from best ask
        yes_analysis = self.orderbook_analyzer.analyze(yes_book, MAX_BET_SIZE)
        no_analysis = self.orderbook_analyzer.analyze(no_book, MAX_BET_SIZE)

        if not yes_analysis or not no_analysis:
            return None

        yes_prob = yes_analysis["implied_probability"]
        no_prob = no_analysis["implied_probability"]

        # Determine if either side qualifies
        recommended_side = None
        recommended_token = None
        probability = 0.0
        analysis = None

        if yes_prob >= self.probability_threshold:
            recommended_side = "YES"
            recommended_token = yes_token
            probability = yes_prob
            analysis = yes_analysis
        elif no_prob >= self.probability_threshold:
            recommended_side = "NO"
            recommended_token = no_token
            probability = no_prob
            analysis = no_analysis

        if not recommended_side:
            return None

        # Check liquidity depth — skip if can't fill within slippage tolerance
        if analysis["slippage"] > MAX_SLIPPAGE:
            logger.info(
                "Skipping %s: slippage %.2f%% exceeds max %.2f%%",
                question, analysis["slippage"] * 100, MAX_SLIPPAGE * 100,
            )
            return None

        # Sanity check: implied probabilities from both sides should roughly sum to 1
        prob_sum = yes_prob + no_prob
        if prob_sum < 0.90 or prob_sum > 1.15:
            logger.warning(
                "Market %s has suspicious probability sum: %.3f (YES=%.3f, NO=%.3f)",
                question, prob_sum, yes_prob, no_prob,
            )
            return None

        # Calculate estimated profit
        best_ask = analysis["best_ask"]
        estimated_profit = (1.0 - best_ask) * min(MAX_BET_SIZE, analysis["fillable_size"])

        end_date_str = market.get("endDate") or market.get("end_date_iso") or ""

        result = {
            "condition_id": _sanitize_string(condition_id or ""),
            "question": question,
            "end_date": _sanitize_string(end_date_str),
            "yes_price": yes_analysis["best_ask"],
            "no_price": no_analysis["best_ask"],
            "yes_probability": yes_prob,
            "no_probability": no_prob,
            "recommended_side": recommended_side,
            "recommended_token": recommended_token,
            "probability": probability,
            "best_ask": best_ask,
            "spread": analysis["spread"],
            "slippage": analysis["slippage"],
            "fillable_size": analysis["fillable_size"],
            "estimated_profit": round(estimated_profit, 4),
        }

        logger.info(
            "Qualified market: %s | %s@%.1f%% | est profit $%.2f",
            question, recommended_side, probability * 100, estimated_profit,
        )
        return result

    def scan(self) -> list[dict]:
        """Run a full scan: fetch markets, filter same-day, analyze each."""
        logger.info("Starting market scan...")
        markets = self.fetch_active_markets()
        same_day = self.filter_same_day_markets(markets)

        qualified = []
        for market in same_day:
            result = self.analyze_market(market)
            if result:
                qualified.append(result)

        # Sort by probability descending
        qualified.sort(key=lambda x: x["probability"], reverse=True)
        logger.info("Scan complete: %d qualified markets found", len(qualified))
        return qualified
