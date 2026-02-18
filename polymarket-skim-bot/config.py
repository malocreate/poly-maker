"""
Configuration module for the Polymarket Skim Bot.
Loads all settings from environment variables via .env file.
"""

import os
import logging
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# --- API Credentials (loaded from .env, never hardcoded) ---
PRIVATE_KEY: str | None = os.getenv("PRIVATE_KEY")
POLYMARKET_API_KEY: str | None = os.getenv("POLYMARKET_API_KEY")
POLYMARKET_API_SECRET: str | None = os.getenv("POLYMARKET_API_SECRET")
POLYMARKET_PASSPHRASE: str | None = os.getenv("POLYMARKET_PASSPHRASE")
FUNDER: str | None = os.getenv("FUNDER")
SIGNATURE_TYPE: int = int(os.getenv("SIGNATURE_TYPE", "0"))

# --- API Endpoints ---
CLOB_API_URL = "https://clob.polymarket.com"
GAMMA_API_URL = "https://gamma-api.polymarket.com"
CHAIN_ID = 137  # Polygon mainnet

# --- Trading Thresholds ---
DEFAULT_PROBABILITY_THRESHOLD = 0.85
MAX_BET_SIZE = 20.0  # USDC — hard cap, cannot be overridden
DEFAULT_BET_SIZE = 10.0  # USDC
DAILY_LOSS_LIMIT = 50.0  # USDC
MAX_SLIPPAGE = 0.02  # 2%
SCAN_INTERVAL_SECONDS = 60

# --- Dry Run Mode ---
DRY_RUN: bool = os.getenv("DRY_RUN", "true").lower() == "true"

# --- Logging ---
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_DIR = Path("logs")
LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_DIR / "bot.log"),
    ],
)

logger = logging.getLogger("skim-bot")


def validate_config() -> list[str]:
    """Validate that required configuration is present. Returns list of errors."""
    errors = []
    if not PRIVATE_KEY:
        errors.append("PRIVATE_KEY is not set in .env")
    if not FUNDER:
        errors.append("FUNDER is not set in .env")
    if SIGNATURE_TYPE not in (0, 1, 2):
        errors.append(f"SIGNATURE_TYPE must be 0, 1, or 2 (got {SIGNATURE_TYPE})")
    return errors
