"""
Position Tracker Module

Tracks open positions, calculates P&L, and maintains trade history summaries.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import LOG_DIR

logger = logging.getLogger("skim-bot.positions")


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Safely parse a float."""
    try:
        result = float(value)
        return default if result != result else result
    except (ValueError, TypeError):
        return default


class PositionTracker:
    """Tracks open positions and computes P&L."""

    def __init__(self):
        self._positions: dict[str, dict] = {}  # condition_id -> position
        self._state_path = LOG_DIR / "positions.json"
        self._load_state()
        logger.info("PositionTracker initialized with %d positions", len(self._positions))

    def _load_state(self):
        """Load persisted position state."""
        try:
            if self._state_path.exists():
                with open(self._state_path) as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._positions = data
        except (OSError, json.JSONDecodeError):
            logger.warning("Failed to load position state, starting fresh")
            self._positions = {}

    def _save_state(self):
        """Persist position state to disk."""
        try:
            with open(self._state_path, "w") as f:
                json.dump(self._positions, f, indent=2)
        except OSError:
            logger.error("Failed to save position state")

    def add_position(self, trade: dict):
        """Add or update a position from an executed trade."""
        condition_id = trade.get("condition_id", "")
        if not condition_id:
            return

        existing = self._positions.get(condition_id)
        entry_price = _safe_float(trade.get("price"))
        size = _safe_float(trade.get("size"))
        cost = _safe_float(trade.get("cost"))

        if existing:
            # Average into existing position
            old_size = _safe_float(existing.get("size"))
            old_cost = _safe_float(existing.get("total_cost"))
            new_size = old_size + size
            new_cost = old_cost + cost
            existing["size"] = round(new_size, 4)
            existing["total_cost"] = round(new_cost, 4)
            existing["avg_price"] = round(new_cost / new_size, 6) if new_size > 0 else 0
            existing["updated_at"] = datetime.now(timezone.utc).isoformat()
        else:
            self._positions[condition_id] = {
                "condition_id": condition_id,
                "question": trade.get("question", "")[:500],
                "side": trade.get("side", ""),
                "token_id": trade.get("token_id", ""),
                "size": round(size, 4),
                "avg_price": round(entry_price, 6),
                "total_cost": round(cost, 4),
                "current_price": entry_price,
                "unrealized_pnl": 0.0,
                "realized_pnl": 0.0,
                "status": "open",
                "opened_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }

        self._save_state()
        logger.info("Position updated: %s (size=%.1f, cost=$%.2f)", condition_id[:12], size, cost)

    def update_price(self, condition_id: str, current_price: float):
        """Update the current market price for a position and recalculate P&L."""
        pos = self._positions.get(condition_id)
        if not pos:
            return

        current_price = _safe_float(current_price)
        pos["current_price"] = current_price
        pos["unrealized_pnl"] = round(
            (current_price - pos["avg_price"]) * pos["size"], 4
        )
        pos["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._save_state()

    def close_position(self, condition_id: str, close_price: float, resolved: bool = False):
        """Close a position and calculate realized P&L."""
        pos = self._positions.get(condition_id)
        if not pos:
            return

        close_price = _safe_float(close_price)
        realized = (close_price - pos["avg_price"]) * pos["size"]
        pos["realized_pnl"] = round(realized, 4)
        pos["unrealized_pnl"] = 0.0
        pos["current_price"] = close_price
        pos["status"] = "resolved" if resolved else "closed"
        pos["closed_at"] = datetime.now(timezone.utc).isoformat()
        self._save_state()

        logger.info(
            "Position closed: %s | P&L: $%.2f",
            pos["question"][:40], realized,
        )
        return realized

    def get_open_positions(self) -> list[dict]:
        """Get all open positions."""
        return [p for p in self._positions.values() if p.get("status") == "open"]

    def get_all_positions(self) -> list[dict]:
        """Get all positions (open and closed)."""
        return list(self._positions.values())

    def get_portfolio_summary(self) -> dict:
        """Calculate portfolio-level summary stats."""
        positions = list(self._positions.values())
        open_positions = [p for p in positions if p.get("status") == "open"]
        closed_positions = [p for p in positions if p.get("status") in ("closed", "resolved")]

        total_invested = sum(_safe_float(p.get("total_cost")) for p in open_positions)
        total_unrealized = sum(_safe_float(p.get("unrealized_pnl")) for p in open_positions)
        total_realized = sum(_safe_float(p.get("realized_pnl")) for p in closed_positions)

        wins = sum(1 for p in closed_positions if _safe_float(p.get("realized_pnl")) > 0)
        losses = sum(1 for p in closed_positions if _safe_float(p.get("realized_pnl")) < 0)

        return {
            "open_positions": len(open_positions),
            "closed_positions": len(closed_positions),
            "total_invested": round(total_invested, 2),
            "unrealized_pnl": round(total_unrealized, 2),
            "realized_pnl": round(total_realized, 2),
            "total_pnl": round(total_unrealized + total_realized, 2),
            "wins": wins,
            "losses": losses,
            "win_rate": round(wins / (wins + losses), 2) if (wins + losses) > 0 else 0.0,
        }
