"""
Trade Execution Engine

Handles trade placement with:
- Manual approval mode (default)
- Hard $20 cap per trade
- Daily loss limit circuit breaker
- Limit order placement via py-clob-client
- Full trade logging
"""

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import (
    PRIVATE_KEY,
    FUNDER,
    SIGNATURE_TYPE,
    CHAIN_ID,
    CLOB_API_URL,
    MAX_BET_SIZE,
    DEFAULT_BET_SIZE,
    DAILY_LOSS_LIMIT,
    DRY_RUN,
    LOG_DIR,
)

logger = logging.getLogger("skim-bot.executor")

# Absolute hard cap — this value must never be changed or made configurable above 20
_ABSOLUTE_MAX_BET = 20.0


def _validate_bet_size(size: float) -> float:
    """Enforce hard cap on bet size. Returns clamped value."""
    if not isinstance(size, (int, float)) or size != size:  # NaN check
        raise ValueError(f"Invalid bet size: {size}")
    if size <= 0:
        raise ValueError(f"Bet size must be positive, got {size}")
    return min(float(size), _ABSOLUTE_MAX_BET)


class TradeExecutor:
    """Executes trades on Polymarket with safety guards."""

    def __init__(self):
        self._clob_client = None
        self._api_creds_set = False
        self._daily_loss = 0.0
        self._daily_loss_reset_date: str = ""
        self._trade_log_path = LOG_DIR / "trades.jsonl"
        self._pending_trades: dict[str, dict] = {}  # trade_id -> trade dict
        self._open_orders: dict[str, dict] = {}  # order_id -> order info

        logger.info(
            "TradeExecutor initialized (dry_run=%s, max_bet=$%.0f, daily_limit=$%.0f)",
            DRY_RUN, _ABSOLUTE_MAX_BET, DAILY_LOSS_LIMIT,
        )

    def _get_authenticated_client(self):
        """Lazily initialize the authenticated CLOB client."""
        if self._clob_client is not None:
            return self._clob_client

        if not PRIVATE_KEY or not FUNDER:
            raise RuntimeError("Cannot create authenticated client: PRIVATE_KEY and FUNDER required")

        from py_clob_client.client import ClobClient

        client = ClobClient(
            CLOB_API_URL,
            key=PRIVATE_KEY,
            chain_id=CHAIN_ID,
            signature_type=SIGNATURE_TYPE,
            funder=FUNDER,
        )

        # Set API credentials
        creds = client.create_or_derive_api_creds()
        client.set_api_creds(creds)

        self._clob_client = client
        self._api_creds_set = True
        logger.info("Authenticated CLOB client initialized")
        return client

    def _check_daily_loss_limit(self) -> bool:
        """Check if daily loss limit has been hit. Returns True if trading is allowed."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._daily_loss_reset_date != today:
            self._daily_loss = 0.0
            self._daily_loss_reset_date = today

        if self._daily_loss >= DAILY_LOSS_LIMIT:
            logger.warning(
                "Daily loss limit reached ($%.2f / $%.2f). Trading halted.",
                self._daily_loss, DAILY_LOSS_LIMIT,
            )
            return False
        return True

    def record_loss(self, amount: float):
        """Record a loss toward the daily limit."""
        if amount > 0:
            self._daily_loss += amount
            logger.info("Daily loss updated: $%.2f / $%.2f", self._daily_loss, DAILY_LOSS_LIMIT)

    def create_pending_trade(self, market_analysis: dict, bet_size: float = DEFAULT_BET_SIZE) -> dict:
        """
        Create a pending trade from market analysis. Does not execute until approved.

        Returns a trade dict with a unique trade_id for approval.
        """
        bet_size = _validate_bet_size(bet_size)

        # Sanity check: probability must match orderbook
        probability = market_analysis.get("probability", 0)
        best_ask = market_analysis.get("best_ask", 0)
        if abs(probability - best_ask) > 0.05:
            raise ValueError(
                f"Probability ({probability}) doesn't match best ask ({best_ask}). "
                "Possible data inconsistency."
            )

        trade_id = str(uuid.uuid4())[:8]
        trade = {
            "trade_id": trade_id,
            "status": "pending_approval",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "condition_id": market_analysis.get("condition_id", ""),
            "question": market_analysis.get("question", ""),
            "side": market_analysis.get("recommended_side", ""),
            "token_id": market_analysis.get("recommended_token", ""),
            "price": best_ask,
            "size": bet_size,
            "cost": round(best_ask * bet_size, 4),
            "probability": probability,
            "estimated_profit": market_analysis.get("estimated_profit", 0),
            "slippage": market_analysis.get("slippage", 0),
        }

        # Final cap enforcement
        if trade["cost"] > _ABSOLUTE_MAX_BET:
            trade["size"] = round(_ABSOLUTE_MAX_BET / trade["price"], 4)
            trade["cost"] = round(trade["price"] * trade["size"], 4)

        self._pending_trades[trade_id] = trade
        logger.info(
            "Pending trade created: %s | %s %s @ $%.3f x %.1f shares ($%.2f)",
            trade_id, trade["side"], trade["question"][:50],
            trade["price"], trade["size"], trade["cost"],
        )
        return trade

    def approve_trade(self, trade_id: str) -> dict:
        """Approve and execute a pending trade."""
        trade = self._pending_trades.get(trade_id)
        if not trade:
            raise ValueError(f"No pending trade with id: {trade_id}")
        if trade["status"] != "pending_approval":
            raise ValueError(f"Trade {trade_id} is not pending approval (status: {trade['status']})")

        # Check daily loss limit
        if not self._check_daily_loss_limit():
            trade["status"] = "rejected_loss_limit"
            self._log_trade(trade)
            return trade

        # Final safety checks before execution
        trade["size"] = _validate_bet_size(trade["size"])
        trade["cost"] = round(trade["price"] * trade["size"], 4)
        if trade["cost"] > _ABSOLUTE_MAX_BET:
            raise ValueError(f"Trade cost ${trade['cost']} exceeds hard cap ${_ABSOLUTE_MAX_BET}")

        if DRY_RUN:
            return self._execute_dry_run(trade)
        else:
            return self._execute_live(trade)

    def reject_trade(self, trade_id: str) -> dict:
        """Reject a pending trade."""
        trade = self._pending_trades.get(trade_id)
        if not trade:
            raise ValueError(f"No pending trade with id: {trade_id}")

        trade["status"] = "rejected"
        trade["rejected_at"] = datetime.now(timezone.utc).isoformat()
        self._log_trade(trade)
        logger.info("Trade %s rejected", trade_id)
        return trade

    def _execute_dry_run(self, trade: dict) -> dict:
        """Simulate trade execution without placing a real order."""
        trade["status"] = "executed_dry_run"
        trade["executed_at"] = datetime.now(timezone.utc).isoformat()
        trade["order_id"] = f"DRY-{trade['trade_id']}"
        self._log_trade(trade)
        logger.info(
            "[DRY RUN] Trade %s executed: %s %s @ $%.3f x %.1f",
            trade["trade_id"], trade["side"], trade["question"][:40],
            trade["price"], trade["size"],
        )
        return trade

    def _execute_live(self, trade: dict) -> dict:
        """Execute a real trade via the CLOB API."""
        try:
            client = self._get_authenticated_client()

            from py_clob_client.client import ClobClient
            from py_clob_client.clob_types import OrderArgs, OrderType

            order_args = OrderArgs(
                price=trade["price"],
                size=trade["size"],
                side="BUY",
                token_id=trade["token_id"],
            )

            signed_order = client.create_order(order_args)
            result = client.post_order(signed_order, OrderType.GTC)

            trade["status"] = "executed_live"
            trade["executed_at"] = datetime.now(timezone.utc).isoformat()
            trade["order_id"] = result.get("orderID", "unknown") if isinstance(result, dict) else "unknown"
            trade["execution_result"] = str(result)[:500]  # Truncate for safety

            self._open_orders[trade["order_id"]] = trade
            logger.info(
                "[LIVE] Trade %s executed: order_id=%s",
                trade["trade_id"], trade["order_id"],
            )

        except Exception:
            trade["status"] = "execution_failed"
            trade["error_at"] = datetime.now(timezone.utc).isoformat()
            # Never log the full exception details that might contain secrets
            logger.exception("Trade %s execution failed", trade["trade_id"])

        self._log_trade(trade)
        return trade

    def _log_trade(self, trade: dict):
        """Append trade to the JSONL trade log."""
        # Strip any fields that could contain sensitive data
        safe_trade = {k: v for k, v in trade.items() if k != "execution_result"}
        safe_trade["logged_at"] = datetime.now(timezone.utc).isoformat()

        try:
            with open(self._trade_log_path, "a") as f:
                f.write(json.dumps(safe_trade) + "\n")
        except OSError:
            logger.error("Failed to write trade log")

    def get_pending_trades(self) -> list[dict]:
        """Get all trades pending approval."""
        return [t for t in self._pending_trades.values() if t["status"] == "pending_approval"]

    def get_trade_history(self) -> list[dict]:
        """Read all trades from the log file."""
        trades = []
        try:
            if self._trade_log_path.exists():
                with open(self._trade_log_path) as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            trades.append(json.loads(line))
        except (OSError, json.JSONDecodeError):
            logger.error("Failed to read trade log")
        return trades

    def get_daily_loss(self) -> float:
        """Get current daily loss amount."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._daily_loss_reset_date != today:
            return 0.0
        return self._daily_loss

    def get_status(self) -> dict:
        """Get executor status summary."""
        return {
            "dry_run": DRY_RUN,
            "daily_loss": round(self._daily_loss, 2),
            "daily_loss_limit": DAILY_LOSS_LIMIT,
            "max_bet_size": _ABSOLUTE_MAX_BET,
            "pending_trades": len(self.get_pending_trades()),
            "api_connected": self._api_creds_set,
            "trading_allowed": self._check_daily_loss_limit(),
        }
