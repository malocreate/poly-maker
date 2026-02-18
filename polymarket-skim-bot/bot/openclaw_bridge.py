"""
OpenClaw Integration Bridge

Provides a clean interface for the OpenClaw multi-agent system to:
- Submit trade recommendations
- Receive trade results

All incoming data from OpenClaw is treated as UNTRUSTED and fully validated.

Expected Trade Recommendation Format:
{
    "condition_id": str,       # Polymarket market condition ID
    "question": str,           # Market question (for display)
    "recommended_side": str,   # "YES" or "NO"
    "recommended_token": str,  # Token ID to buy
    "probability": float,      # Estimated probability (0.0-1.0)
    "confidence": float,       # Agent confidence (0.0-1.0)
    "bet_size": float,         # Suggested bet size in USDC (will be capped at $20)
    "reasoning": str,          # Agent's reasoning (for display/logging)
    "agent_id": str,           # Which agent made this recommendation
    "timestamp": str,          # ISO timestamp of recommendation
}
"""

import logging
import re
from datetime import datetime, timezone
from typing import Any

from config import MAX_BET_SIZE

logger = logging.getLogger("skim-bot.openclaw")

# Validation constants
_MAX_STRING_LENGTH = 1000
_VALID_SIDES = {"YES", "NO"}
_TOKEN_ID_PATTERN = re.compile(r"^[a-zA-Z0-9]{1,200}$")
_CONDITION_ID_PATTERN = re.compile(r"^0x[a-fA-F0-9]{64}$|^[a-zA-Z0-9]{1,200}$")
_ABSOLUTE_MAX_BET = 20.0


class ValidationError(Exception):
    """Raised when trade recommendation fails validation."""
    pass


def _sanitize_string(value: Any, field_name: str, max_length: int = _MAX_STRING_LENGTH) -> str:
    """
    Sanitize a string field from agent output.
    Rejects anything that isn't a plain string. Strips control characters.
    """
    if not isinstance(value, str):
        raise ValidationError(f"Field '{field_name}' must be a string, got {type(value).__name__}")
    # Strip null bytes and control characters (except newline/tab for reasoning)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
    return cleaned


def _validate_float(value: Any, field_name: str, min_val: float = 0.0, max_val: float = 1.0) -> float:
    """Validate and clamp a float field."""
    if isinstance(value, bool):
        raise ValidationError(f"Field '{field_name}' must be a number, got bool")
    if not isinstance(value, (int, float)):
        raise ValidationError(f"Field '{field_name}' must be a number, got {type(value).__name__}")
    f = float(value)
    if f != f:  # NaN
        raise ValidationError(f"Field '{field_name}' is NaN")
    if f < min_val or f > max_val:
        raise ValidationError(f"Field '{field_name}' must be between {min_val} and {max_val}, got {f}")
    return f


def validate_trade_recommendation(raw: Any) -> dict:
    """
    Validate and sanitize a trade recommendation from OpenClaw.

    Treats all input as untrusted. Enforces strict type checks,
    value ranges, and format requirements.

    Returns a clean, validated recommendation dict.
    Raises ValidationError on any invalid input.
    """
    if not isinstance(raw, dict):
        raise ValidationError(f"Recommendation must be a dict, got {type(raw).__name__}")

    # Required fields
    required = ["condition_id", "recommended_side", "recommended_token", "probability", "bet_size"]
    for field in required:
        if field not in raw:
            raise ValidationError(f"Missing required field: '{field}'")

    # Validate each field
    condition_id = _sanitize_string(raw["condition_id"], "condition_id", max_length=200)
    if not _CONDITION_ID_PATTERN.match(condition_id):
        raise ValidationError(f"Invalid condition_id format: {condition_id[:50]}")

    recommended_side = _sanitize_string(raw["recommended_side"], "recommended_side", max_length=10)
    if recommended_side not in _VALID_SIDES:
        raise ValidationError(f"recommended_side must be 'YES' or 'NO', got '{recommended_side}'")

    recommended_token = _sanitize_string(raw["recommended_token"], "recommended_token", max_length=200)
    if not _TOKEN_ID_PATTERN.match(recommended_token):
        raise ValidationError(f"Invalid recommended_token format")

    probability = _validate_float(raw["probability"], "probability", 0.0, 1.0)
    bet_size = _validate_float(raw["bet_size"], "bet_size", 0.01, _ABSOLUTE_MAX_BET)

    # Optional fields
    question = _sanitize_string(raw.get("question", ""), "question", max_length=500)
    confidence = _validate_float(raw.get("confidence", 0.5), "confidence", 0.0, 1.0)
    reasoning = _sanitize_string(raw.get("reasoning", ""), "reasoning", max_length=2000)
    agent_id = _sanitize_string(raw.get("agent_id", "unknown"), "agent_id", max_length=100)
    timestamp = _sanitize_string(
        raw.get("timestamp", datetime.now(timezone.utc).isoformat()),
        "timestamp", max_length=50,
    )

    return {
        "condition_id": condition_id,
        "question": question,
        "recommended_side": recommended_side,
        "recommended_token": recommended_token,
        "probability": probability,
        "confidence": confidence,
        "bet_size": min(bet_size, _ABSOLUTE_MAX_BET),
        "reasoning": reasoning,
        "agent_id": agent_id,
        "timestamp": timestamp,
        "source": "openclaw",
    }


def get_trade_recommendations() -> list[dict]:
    """
    Stub: Returns a list of trade recommendations from OpenClaw.

    In the future, this will:
    1. Poll the OpenClaw agent system for new recommendations
    2. Validate and sanitize each recommendation
    3. Return the list of validated recommendations

    For now, returns an empty list. Wire this to your OpenClaw system.
    """
    # TODO: Implement OpenClaw polling/webhook integration
    # Example future implementation:
    #   raw_recs = openclaw_client.get_recommendations()
    #   validated = []
    #   for raw in raw_recs:
    #       try:
    #           validated.append(validate_trade_recommendation(raw))
    #       except ValidationError as e:
    #           logger.warning("Rejected recommendation: %s", e)
    #   return validated
    return []


def submit_trade_for_approval(trade: dict) -> dict:
    """
    Stub: Submit a validated trade to the approval queue.

    In the future, this will forward the trade to the OpenClaw
    system for logging/tracking.

    Returns the trade dict with a submission status.
    """
    # Validate the trade before submission
    if not isinstance(trade, dict):
        raise ValidationError("Trade must be a dict")

    required_fields = ["condition_id", "side", "price", "size"]
    for field in required_fields:
        if field not in trade:
            raise ValidationError(f"Trade missing required field: {field}")

    # TODO: Forward to OpenClaw tracking system
    logger.info(
        "Trade submitted for approval: %s %s @ $%.3f",
        trade.get("side"), trade.get("question", "")[:40], trade.get("price", 0),
    )

    return {
        "status": "submitted",
        "trade": trade,
    }
