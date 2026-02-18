"""
Web UI Server

FastAPI backend serving the dashboard, trade approval panel,
position tracker, and settings.
"""

import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from config import (
    DEFAULT_PROBABILITY_THRESHOLD,
    MAX_BET_SIZE,
    DEFAULT_BET_SIZE,
    DAILY_LOSS_LIMIT,
    SCAN_INTERVAL_SECONDS,
    DRY_RUN,
)
from bot.scanner import MarketScanner
from bot.executor import TradeExecutor
from bot.position_tracker import PositionTracker
from bot.openclaw_bridge import (
    get_trade_recommendations,
    validate_trade_recommendation,
    submit_trade_for_approval,
    ValidationError,
)

logger = logging.getLogger("skim-bot.ui")

# --- Global state ---
scanner = MarketScanner()
executor = TradeExecutor()
positions = PositionTracker()
_latest_scan_results: list[dict] = []
_scan_lock = threading.Lock()
_scan_thread: threading.Thread | None = None
_scan_running = False

# --- Settings (mutable at runtime) ---
_settings = {
    "probability_threshold": DEFAULT_PROBABILITY_THRESHOLD,
    "max_bet_size": min(DEFAULT_BET_SIZE, MAX_BET_SIZE),
    "daily_loss_limit": DAILY_LOSS_LIMIT,
    "scan_interval": SCAN_INTERVAL_SECONDS,
    "dry_run": DRY_RUN,
}

_ABSOLUTE_MAX_BET = 20.0  # Hard cap — never overridable


def _scan_loop():
    """Background thread that periodically scans for markets."""
    global _latest_scan_results, _scan_running
    _scan_running = True
    logger.info("Background scanner started (interval=%ds)", _settings["scan_interval"])

    while _scan_running:
        try:
            scanner.probability_threshold = _settings["probability_threshold"]
            results = scanner.scan()
            with _scan_lock:
                _latest_scan_results = results

            # Auto-create pending trades for qualifying markets
            for market in results:
                existing = executor.get_pending_trades()
                already_pending = any(
                    t.get("condition_id") == market.get("condition_id")
                    for t in existing
                )
                if not already_pending:
                    try:
                        executor.create_pending_trade(market, _settings["max_bet_size"])
                    except ValueError as e:
                        logger.warning("Skipped trade creation: %s", e)

        except Exception:
            logger.exception("Scan loop error")

        # Sleep in small intervals so we can stop quickly
        for _ in range(int(_settings["scan_interval"])):
            if not _scan_running:
                break
            time.sleep(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start background scanner on app startup, stop on shutdown."""
    global _scan_thread
    _scan_thread = threading.Thread(target=_scan_loop, daemon=True)
    _scan_thread.start()
    yield
    global _scan_running
    _scan_running = False


# --- App setup ---
app = FastAPI(title="Polymarket Skim Bot", lifespan=lifespan)

ui_dir = Path(__file__).parent
app.mount("/static", StaticFiles(directory=ui_dir / "static"), name="static")
templates = Jinja2Templates(directory=ui_dir / "templates")


# --- Pydantic models for request validation ---
class ApproveTradeRequest(BaseModel):
    trade_id: str = Field(..., min_length=1, max_length=50)
    bet_size: float | None = Field(None, gt=0, le=_ABSOLUTE_MAX_BET)


class RejectTradeRequest(BaseModel):
    trade_id: str = Field(..., min_length=1, max_length=50)


class SettingsUpdate(BaseModel):
    probability_threshold: float | None = Field(None, ge=0.5, le=0.99)
    max_bet_size: float | None = Field(None, gt=0, le=_ABSOLUTE_MAX_BET)
    daily_loss_limit: float | None = Field(None, gt=0, le=500)
    scan_interval: int | None = Field(None, ge=10, le=3600)


class OpenClawRecommendation(BaseModel):
    """Wrapper for incoming OpenClaw recommendations."""
    recommendation: dict


# --- HTML routes ---
@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    """Serve the main dashboard page."""
    return templates.TemplateResponse("dashboard.html", {"request": request})


# --- API routes ---
@app.get("/api/markets")
async def get_markets():
    """Get latest scan results."""
    with _scan_lock:
        return JSONResponse(content={"markets": _latest_scan_results})


@app.get("/api/trades/pending")
async def get_pending_trades():
    """Get all trades pending approval."""
    return JSONResponse(content={"trades": executor.get_pending_trades()})


@app.get("/api/trades/history")
async def get_trade_history():
    """Get trade execution history."""
    return JSONResponse(content={"trades": executor.get_trade_history()})


@app.post("/api/trades/approve")
async def approve_trade(req: ApproveTradeRequest):
    """Approve a pending trade for execution."""
    try:
        # Update bet size if provided
        if req.bet_size is not None:
            trade = executor._pending_trades.get(req.trade_id)
            if trade:
                capped_size = min(req.bet_size, _ABSOLUTE_MAX_BET)
                trade["size"] = capped_size
                trade["cost"] = round(trade["price"] * capped_size, 4)

        result = executor.approve_trade(req.trade_id)

        # Track position if executed
        if result.get("status") in ("executed_live", "executed_dry_run"):
            positions.add_position(result)

        return JSONResponse(content={"trade": result})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/trades/reject")
async def reject_trade(req: RejectTradeRequest):
    """Reject a pending trade."""
    try:
        result = executor.reject_trade(req.trade_id)
        return JSONResponse(content={"trade": result})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/positions")
async def get_positions():
    """Get all positions and portfolio summary."""
    return JSONResponse(content={
        "positions": positions.get_all_positions(),
        "summary": positions.get_portfolio_summary(),
    })


@app.get("/api/status")
async def get_status():
    """Get bot status overview."""
    return JSONResponse(content={
        "executor": executor.get_status(),
        "settings": _settings,
        "scan_results_count": len(_latest_scan_results),
    })


@app.get("/api/settings")
async def get_settings():
    """Get current settings."""
    return JSONResponse(content={"settings": _settings})


@app.post("/api/settings")
async def update_settings(req: SettingsUpdate):
    """Update bot settings. max_bet_size is hard-capped at $20."""
    if req.probability_threshold is not None:
        _settings["probability_threshold"] = req.probability_threshold
    if req.max_bet_size is not None:
        _settings["max_bet_size"] = min(req.max_bet_size, _ABSOLUTE_MAX_BET)
    if req.daily_loss_limit is not None:
        _settings["daily_loss_limit"] = req.daily_loss_limit
    if req.scan_interval is not None:
        _settings["scan_interval"] = req.scan_interval

    logger.info("Settings updated: %s", _settings)
    return JSONResponse(content={"settings": _settings})


@app.post("/api/openclaw/recommend")
async def receive_openclaw_recommendation(req: OpenClawRecommendation):
    """
    Receive a trade recommendation from OpenClaw.
    All input is treated as untrusted and fully validated.
    """
    try:
        validated = validate_trade_recommendation(req.recommendation)
        result = submit_trade_for_approval(validated)

        # Create a pending trade from the recommendation
        market_analysis = {
            "condition_id": validated["condition_id"],
            "question": validated["question"],
            "recommended_side": validated["recommended_side"],
            "recommended_token": validated["recommended_token"],
            "probability": validated["probability"],
            "best_ask": validated["probability"],
            "estimated_profit": 0,
            "slippage": 0,
        }
        trade = executor.create_pending_trade(market_analysis, validated["bet_size"])
        return JSONResponse(content={"status": "accepted", "trade": trade})

    except ValidationError as e:
        logger.warning("Rejected OpenClaw recommendation: %s", e)
        raise HTTPException(status_code=422, detail=str(e))


@app.post("/api/scan/trigger")
async def trigger_scan():
    """Manually trigger a market scan."""
    try:
        scanner.probability_threshold = _settings["probability_threshold"]
        results = scanner.scan()
        with _scan_lock:
            global _latest_scan_results
            _latest_scan_results = results
        return JSONResponse(content={"markets": results})
    except Exception as e:
        logger.exception("Manual scan failed")
        raise HTTPException(status_code=500, detail="Scan failed")
