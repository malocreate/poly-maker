"""
Polymarket Skim Bot — Entry Point

Usage:
    # Start the bot with web UI (default: dry run mode)
    python main.py

    # Start with live trading enabled
    python main.py --live

    # Run a single scan without the UI
    python main.py --scan-only

    # Start UI on a specific port
    python main.py --port 8080
"""

import argparse
import logging
import sys

from config import validate_config, DRY_RUN, LOG_DIR

logger = logging.getLogger("skim-bot.main")


def run_scan_only():
    """Run a single market scan and print results."""
    from bot.scanner import MarketScanner

    scanner = MarketScanner()
    results = scanner.scan()

    if not results:
        logger.info("No qualifying markets found.")
        return

    for i, m in enumerate(results, 1):
        logger.info(
            "[%d] %s | %s @ %.1f%% | spread %.2f%% | est profit $%.2f",
            i,
            m["question"][:60],
            m["recommended_side"],
            m["probability"] * 100,
            m["spread"] * 100,
            m["estimated_profit"],
        )


def run_server(port: int, host: str = "127.0.0.1"):
    """Start the FastAPI web UI server."""
    import uvicorn
    from ui.server import app

    logger.info("Starting web UI at http://%s:%d", host, port)
    logger.info("Mode: %s", "DRY RUN" if DRY_RUN else "LIVE TRADING")

    uvicorn.run(app, host=host, port=port, log_level="info")


def main():
    parser = argparse.ArgumentParser(description="Polymarket Skim Bot")
    parser.add_argument("--port", type=int, default=8888, help="Web UI port (default: 8888)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Web UI host (default: 127.0.0.1)")
    parser.add_argument("--scan-only", action="store_true", help="Run a single scan and exit")
    parser.add_argument("--live", action="store_true", help="Enable live trading (overrides DRY_RUN env)")
    args = parser.parse_args()

    # Override dry run if --live flag is passed
    if args.live:
        import config
        config.DRY_RUN = False
        logger.warning("LIVE TRADING MODE ENABLED via --live flag")

    # Validate configuration
    errors = validate_config()
    if errors and not DRY_RUN:
        for err in errors:
            logger.error("Config error: %s", err)
        logger.error("Fix the above errors in .env before running in live mode.")
        sys.exit(1)
    elif errors:
        for err in errors:
            logger.warning("Config warning (dry run): %s", err)

    if args.scan_only:
        run_scan_only()
    else:
        run_server(port=args.port, host=args.host)


if __name__ == "__main__":
    main()
