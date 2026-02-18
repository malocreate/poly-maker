"""
Orderbook Analysis Module

Fetches orderbook data from the CLOB API and calculates:
- Implied probability from best ask prices
- Effective spread
- Slippage for target fill sizes
- Available liquidity depth
"""

import logging
import time
from typing import Any

import requests

from config import CLOB_API_URL, MAX_BET_SIZE

logger = logging.getLogger("skim-bot.orderbook")

_MIN_REQUEST_INTERVAL = 0.15
_last_request_time = 0.0
_MAX_RETRIES = 3
_BACKOFF_BASE = 2


def _clob_get(path: str, params: dict | None = None, timeout: int = 10) -> dict | None:
    """Rate-limited GET to the CLOB API with retries."""
    global _last_request_time

    url = f"{CLOB_API_URL}{path}"
    elapsed = time.monotonic() - _last_request_time
    if elapsed < _MIN_REQUEST_INTERVAL:
        time.sleep(_MIN_REQUEST_INTERVAL - elapsed)

    last_exc = None
    for attempt in range(_MAX_RETRIES):
        try:
            _last_request_time = time.monotonic()
            resp = requests.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            last_exc = e
            if attempt < _MAX_RETRIES - 1:
                wait = _BACKOFF_BASE ** (attempt + 1)
                logger.warning("CLOB request failed (attempt %d): %s", attempt + 1, e)
                time.sleep(wait)

    logger.error("CLOB request failed after %d retries: %s", _MAX_RETRIES, last_exc)
    return None


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Safely parse a float from API data."""
    try:
        result = float(value)
        if result != result:  # NaN check
            return default
        return result
    except (ValueError, TypeError):
        return default


class OrderbookAnalyzer:
    """Analyzes CLOB orderbook data for skim opportunities."""

    def fetch_orderbook(self, token_id: str) -> dict | None:
        """Fetch the full orderbook for a token from the CLOB API."""
        if not token_id or not isinstance(token_id, str):
            return None

        data = _clob_get("/book", params={"token_id": token_id})
        if not data:
            return None

        # Validate response structure
        if not isinstance(data, dict):
            logger.warning("Unexpected orderbook response type: %s", type(data).__name__)
            return None

        return data

    def analyze(self, orderbook: dict, target_fill_usd: float = MAX_BET_SIZE) -> dict | None:
        """
        Analyze orderbook to calculate implied probability, spread, and slippage.

        Returns dict with:
            - implied_probability: float (0-1)
            - best_ask: float (best ask price)
            - best_bid: float (best bid price)
            - spread: float (ask - bid)
            - slippage: float (avg fill price - best ask) / best ask
            - fillable_size: float (max shares fillable within slippage tolerance)
            - depth_usd: float (total USD liquidity on ask side)
        """
        asks = orderbook.get("asks", [])
        bids = orderbook.get("bids", [])

        if not asks:
            return None

        # Parse and sort asks (ascending by price)
        parsed_asks = []
        for ask in asks:
            price = _safe_float(ask.get("price"))
            size = _safe_float(ask.get("size"))
            if 0 < price <= 1.0 and size > 0:
                parsed_asks.append({"price": price, "size": size})
        parsed_asks.sort(key=lambda x: x["price"])

        if not parsed_asks:
            return None

        # Parse and sort bids (descending by price)
        parsed_bids = []
        for bid in bids:
            price = _safe_float(bid.get("price"))
            size = _safe_float(bid.get("size"))
            if 0 < price <= 1.0 and size > 0:
                parsed_bids.append({"price": price, "size": size})
        parsed_bids.sort(key=lambda x: x["price"], reverse=True)

        best_ask = parsed_asks[0]["price"]
        best_bid = parsed_bids[0]["price"] if parsed_bids else 0.0
        spread = best_ask - best_bid if best_bid > 0 else best_ask

        # Implied probability = best ask price
        # (buying at the ask gives you exposure at that probability)
        implied_probability = best_ask

        # Calculate fill simulation: how much can we buy at target_fill_usd?
        fill_result = self._simulate_fill(parsed_asks, target_fill_usd)

        # Calculate total ask-side depth in USD
        depth_usd = sum(a["price"] * a["size"] for a in parsed_asks)

        return {
            "implied_probability": implied_probability,
            "best_ask": best_ask,
            "best_bid": best_bid,
            "spread": round(spread, 6),
            "slippage": fill_result["slippage"],
            "fillable_size": fill_result["fillable_shares"],
            "avg_fill_price": fill_result["avg_price"],
            "depth_usd": round(depth_usd, 2),
        }

    def _simulate_fill(self, sorted_asks: list[dict], target_usd: float) -> dict:
        """
        Simulate filling a buy order for target_usd worth.

        Walks the ask side of the book to determine:
        - How many shares we can buy
        - Average fill price
        - Slippage vs best ask
        """
        if not sorted_asks:
            return {"slippage": 1.0, "fillable_shares": 0.0, "avg_price": 0.0}

        best_ask = sorted_asks[0]["price"]
        remaining_usd = target_usd
        total_shares = 0.0
        total_cost = 0.0

        for level in sorted_asks:
            if remaining_usd <= 0:
                break

            price = level["price"]
            available_shares = level["size"]
            cost_for_all = price * available_shares

            if cost_for_all <= remaining_usd:
                # Take the entire level
                total_shares += available_shares
                total_cost += cost_for_all
                remaining_usd -= cost_for_all
            else:
                # Partial fill at this level
                shares_we_can_buy = remaining_usd / price
                total_shares += shares_we_can_buy
                total_cost += remaining_usd
                remaining_usd = 0

        if total_shares == 0:
            return {"slippage": 1.0, "fillable_shares": 0.0, "avg_price": 0.0}

        avg_price = total_cost / total_shares
        slippage = (avg_price - best_ask) / best_ask if best_ask > 0 else 0.0

        return {
            "slippage": round(max(slippage, 0.0), 6),
            "fillable_shares": round(total_shares, 4),
            "avg_price": round(avg_price, 6),
        }
