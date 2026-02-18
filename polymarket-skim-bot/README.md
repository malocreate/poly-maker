# Polymarket Skim Bot

A Python-based trading bot that identifies and executes near-certain bets on Polymarket events resolving within the same day. Targets markets where one outcome has 85%+ implied probability based on live orderbook data.

## Requirements

- Python 3.10+
- A Polygon wallet funded with USDC
- A Polymarket account (must have completed at least one trade via the Polymarket UI)

## Setup

### 1. Install dependencies

```bash
cd polymarket-skim-bot
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.template .env
```

Edit `.env` with your credentials:

| Variable | Description |
|---|---|
| `PRIVATE_KEY` | Your wallet's private key (hex, without 0x prefix) |
| `FUNDER` | Your Polymarket deposit address |
| `SIGNATURE_TYPE` | `0` for EOA/MetaMask, `1` for email/Magic wallet |
| `POLYMARKET_API_KEY` | CLOB API key (auto-generated on first run) |
| `POLYMARKET_API_SECRET` | CLOB API secret (auto-generated on first run) |
| `POLYMARKET_PASSPHRASE` | CLOB API passphrase (auto-generated on first run) |
| `DRY_RUN` | `true` (default) or `false` for live trading |

### 3. Fund your wallet

The bot operates on **Polygon (MATIC)** using **USDC**:

1. Bridge USDC to Polygon if needed (via [Polygon Bridge](https://wallet.polygon.technology/) or a CEX that supports Polygon USDC withdrawals)
2. Deposit USDC into your Polymarket account via the Polymarket UI
3. Note your Polymarket deposit address — this is your `FUNDER` value
4. For EOA wallets: USDC token allowances must be set before the first trade. The bot will attempt this automatically, but you can also do it manually via the Polymarket UI.

### 4. API Credential Generation

On first run, the bot generates CLOB API credentials from your wallet's private key using `create_or_derive_api_creds()`. These are cached internally. If you want to store them explicitly in `.env` for reference, the values will be logged (at DEBUG level) during the first authenticated connection.

## Usage

### Start the bot (dry run mode — default)

```bash
python main.py
```

Opens a web dashboard at `http://127.0.0.1:8888`.

### Start with live trading

```bash
python main.py --live
```

Or set `DRY_RUN=false` in `.env`.

### Run a single scan (no UI)

```bash
python main.py --scan-only
```

### Custom port

```bash
python main.py --port 9000
```

## Web Dashboard

The dashboard at `http://127.0.0.1:8888` provides:

- **Markets tab**: Live list of today's qualifying markets with probability, spread, and estimated profit
- **Trade Approval tab**: Queue of pending trades with Approve/Reject buttons and adjustable bet size slider
- **Positions tab**: Open positions with P&L, portfolio summary, and win rate
- **Settings tab**: Configure probability threshold, bet size, daily loss limit, and scan interval

### Manual approval flow

1. The scanner identifies qualifying markets (85%+ implied probability, resolving today)
2. Pending trades appear in the Trade Approval tab
3. Adjust the bet size slider if needed (hard cap: $20)
4. Click **Approve** to execute or **Reject** to discard
5. Executed trades appear in the history and positions tabs

## Architecture

```
polymarket-skim-bot/
├── config.py              # Environment loading and constants
├── main.py                # Entry point (CLI + server launch)
├── bot/
│   ├── scanner.py         # Gamma API market discovery + filtering
│   ├── orderbook.py       # CLOB API orderbook analysis
│   ├── executor.py        # Trade execution with safety guards
│   ├── position_tracker.py# Position tracking and P&L
│   └── openclaw_bridge.py # OpenClaw integration stub
├── ui/
│   ├── server.py          # FastAPI backend
│   ├── templates/         # HTML templates
│   └── static/            # CSS + JS
├── tests/
│   ├── test_scanner.py    # Scanner tests
│   ├── test_orderbook.py  # Orderbook analysis tests
│   └── test_security.py   # Security-focused tests
└── logs/                  # Trade logs (gitignored)
```

### API separation

- **Gamma API** (`gamma-api.polymarket.com`): Market discovery, metadata, resolution dates
- **CLOB API** (`clob.polymarket.com`): Orderbook data, order placement, trade execution

### Key modules

- **Scanner**: Fetches markets from Gamma API, filters for same-day resolution, then analyzes each via CLOB orderbook data
- **Orderbook Analyzer**: Calculates implied probability from best ask, simulates fills for slippage analysis, checks liquidity depth
- **Executor**: Places GTC limit orders via py-clob-client, enforces $20 hard cap, tracks daily losses
- **Position Tracker**: Persists open positions to disk, calculates unrealized/realized P&L

## Safety Features

- **Dry run mode** enabled by default — simulates trades without executing
- **$20 hard cap** per trade — enforced at multiple levels, cannot be overridden
- **$50 daily loss limit** — circuit breaker halts trading when reached
- **Manual approval** — no trade executes without explicit user confirmation
- **Slippage check** — skips markets where fill slippage exceeds 2%
- **Probability sanity check** — rejects markets where YES+NO probabilities don't roughly sum to 1
- **Rate limiting** — exponential backoff on all API requests

## OpenClaw Integration

The `bot/openclaw_bridge.py` module provides the interface for the OpenClaw multi-agent system:

- `get_trade_recommendations()` — stub returning trade recommendations (wire to OpenClaw)
- `submit_trade_for_approval(trade)` — sends trade to the approval queue
- `validate_trade_recommendation(raw)` — validates and sanitizes incoming agent data

The `/api/openclaw/recommend` endpoint accepts POST requests with trade recommendations. All input is treated as untrusted and validated against a strict schema.

### Expected recommendation format

```json
{
    "condition_id": "0xabc...",
    "question": "Will X happen?",
    "recommended_side": "YES",
    "recommended_token": "tokenId123",
    "probability": 0.92,
    "confidence": 0.85,
    "bet_size": 15.0,
    "reasoning": "Analysis indicates...",
    "agent_id": "forecaster-v1",
    "timestamp": "2024-01-15T12:00:00Z"
}
```

## Trade Logs

All trades are logged to `logs/trades.jsonl` in JSON Lines format. Each line contains:

```json
{
    "trade_id": "a1b2c3d4",
    "status": "executed_dry_run",
    "created_at": "2024-01-15T12:00:00+00:00",
    "condition_id": "0x...",
    "question": "Market question",
    "side": "YES",
    "price": 0.92,
    "size": 10.0,
    "cost": 9.20,
    "probability": 0.92,
    "executed_at": "2024-01-15T12:00:05+00:00"
}
```

## Running Tests

```bash
pip install pytest
pytest tests/ -v
```

## Security Notes

- All secrets loaded from `.env` only — never hardcoded
- `.env` is gitignored
- No `eval()`, `exec()`, or `os.system()` anywhere in the codebase
- All external API data is validated and sanitized before use
- OpenClaw bridge treats all agent input as untrusted
- Only connects to allowed hosts (clob.polymarket.com, gamma-api.polymarket.com, localhost)
- Trade logs never contain private keys or API secrets
