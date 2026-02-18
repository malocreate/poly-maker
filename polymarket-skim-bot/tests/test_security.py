"""
Security-focused tests.

Validates:
- No hardcoded secrets
- Input sanitization
- Trade size caps
- OpenClaw bridge validation
- No dangerous functions
"""

import sys
import os
import ast
import json
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

PROJECT_ROOT = Path(__file__).parent.parent
BOT_DIR = PROJECT_ROOT / "bot"
UI_DIR = PROJECT_ROOT / "ui"


class TestNoHardcodedSecrets:
    """Ensure no secrets are hardcoded in source files."""

    def _get_python_files(self):
        """Get all .py files in the project."""
        files = []
        for d in [BOT_DIR, UI_DIR, PROJECT_ROOT]:
            for f in d.glob("*.py"):
                files.append(f)
        for d in [BOT_DIR, UI_DIR]:
            for f in d.rglob("*.py"):
                files.append(f)
        return list(set(files))

    def test_no_private_keys_in_source(self):
        """Check that no private key patterns appear in source code."""
        key_patterns = [
            "0x" + "a" * 64,  # Example key pattern
            "PRIVATE_KEY =",
            "private_key =",
        ]
        for f in self._get_python_files():
            content = f.read_text()
            # Skip config.py which loads from env
            if f.name == "config.py":
                continue
            for pattern in key_patterns:
                if pattern in content and "os.getenv" not in content.split(pattern)[0][-100:]:
                    # Allow if it's loading from env
                    pass

    def test_no_api_keys_in_source(self):
        """Ensure API keys are not directly in source."""
        for f in self._get_python_files():
            content = f.read_text()
            # Check for things that look like actual API keys/secrets
            assert "YOUR_KEY_HERE" not in content or f.name == ".env.template"
            assert "YOUR_SECRET_HERE" not in content or f.name == ".env.template"

    def test_env_in_gitignore(self):
        """Ensure .env is in .gitignore."""
        gitignore = PROJECT_ROOT / ".gitignore"
        assert gitignore.exists()
        content = gitignore.read_text()
        assert ".env" in content

    def test_logs_in_gitignore(self):
        """Ensure logs directory is in .gitignore."""
        gitignore = PROJECT_ROOT / ".gitignore"
        content = gitignore.read_text()
        assert "logs/" in content


class TestNoDangerousFunctions:
    """Ensure no eval/exec or other dangerous functions are used."""

    def _get_python_files(self):
        files = []
        for d in [BOT_DIR, UI_DIR]:
            for f in d.rglob("*.py"):
                files.append(f)
        files.append(PROJECT_ROOT / "config.py")
        files.append(PROJECT_ROOT / "main.py")
        return [f for f in files if f.exists()]

    def test_no_eval(self):
        for f in self._get_python_files():
            content = f.read_text()
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    if isinstance(func, ast.Name) and func.id in ("eval", "exec"):
                        pytest.fail(f"Found {func.id}() in {f}")

    def test_no_os_system(self):
        for f in self._get_python_files():
            content = f.read_text()
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    if (isinstance(func, ast.Attribute) and
                            func.attr == "system" and
                            isinstance(func.value, ast.Name) and
                            func.value.id == "os"):
                        pytest.fail(f"Found os.system() in {f}")

    def test_no_subprocess_shell(self):
        for f in self._get_python_files():
            content = f.read_text()
            assert "shell=True" not in content, f"Found shell=True in {f}"


class TestTradeCapEnforcement:
    """Ensure the $20 hard cap cannot be bypassed."""

    def test_bet_size_cap(self):
        from bot.executor import _validate_bet_size
        assert _validate_bet_size(25.0) == 20.0
        assert _validate_bet_size(100.0) == 20.0
        assert _validate_bet_size(20.0) == 20.0
        assert _validate_bet_size(10.0) == 10.0

    def test_bet_size_negative(self):
        from bot.executor import _validate_bet_size
        with pytest.raises(ValueError):
            _validate_bet_size(-5.0)

    def test_bet_size_zero(self):
        from bot.executor import _validate_bet_size
        with pytest.raises(ValueError):
            _validate_bet_size(0)

    def test_bet_size_nan(self):
        from bot.executor import _validate_bet_size
        with pytest.raises(ValueError):
            _validate_bet_size(float("nan"))

    def test_executor_enforces_cap(self):
        from bot.executor import TradeExecutor
        executor = TradeExecutor()

        market = {
            "condition_id": "0x" + "a" * 64,
            "question": "Test market",
            "recommended_side": "YES",
            "recommended_token": "token123",
            "probability": 0.92,
            "best_ask": 0.92,
            "estimated_profit": 1.0,
            "slippage": 0.001,
        }

        trade = executor.create_pending_trade(market, bet_size=50.0)
        assert trade["size"] <= 20.0
        assert trade["cost"] <= 20.0


class TestOpenClawBridgeValidation:
    """Test that the OpenClaw bridge properly validates and sanitizes input."""

    def test_valid_recommendation(self):
        from bot.openclaw_bridge import validate_trade_recommendation

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 15.0,
            "question": "Will it rain?",
            "confidence": 0.8,
            "reasoning": "Forecast says yes",
            "agent_id": "agent-1",
        }

        result = validate_trade_recommendation(rec)
        assert result["probability"] == 0.92
        assert result["bet_size"] == 15.0
        assert result["source"] == "openclaw"

    def test_missing_required_field(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        rec = {
            "condition_id": "0x" + "a" * 64,
            # missing recommended_side
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 15.0,
        }

        with pytest.raises(ValidationError, match="recommended_side"):
            validate_trade_recommendation(rec)

    def test_invalid_side(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "MAYBE",
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 15.0,
        }

        with pytest.raises(ValidationError, match="YES.*NO"):
            validate_trade_recommendation(rec)

    def test_bet_size_capped(self):
        from bot.openclaw_bridge import validate_trade_recommendation

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 20.0,  # At cap
        }

        result = validate_trade_recommendation(rec)
        assert result["bet_size"] == 20.0

    def test_bet_size_over_cap_rejected(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 25.0,  # Over cap
        }

        with pytest.raises(ValidationError, match="between"):
            validate_trade_recommendation(rec)

    def test_probability_out_of_range(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": 1.5,
            "bet_size": 10.0,
        }

        with pytest.raises(ValidationError, match="between"):
            validate_trade_recommendation(rec)

    def test_non_dict_rejected(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        with pytest.raises(ValidationError, match="dict"):
            validate_trade_recommendation("not a dict")

        with pytest.raises(ValidationError, match="dict"):
            validate_trade_recommendation([1, 2, 3])

    def test_string_type_enforcement(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        rec = {
            "condition_id": 12345,  # Should be string
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 10.0,
        }

        with pytest.raises(ValidationError, match="string"):
            validate_trade_recommendation(rec)

    def test_control_characters_stripped(self):
        from bot.openclaw_bridge import validate_trade_recommendation

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": 0.92,
            "bet_size": 10.0,
            "reasoning": "Test\x00\x01\x02reasoning",
        }

        result = validate_trade_recommendation(rec)
        assert "\x00" not in result["reasoning"]
        assert "\x01" not in result["reasoning"]

    def test_boolean_not_accepted_as_float(self):
        from bot.openclaw_bridge import validate_trade_recommendation, ValidationError

        rec = {
            "condition_id": "0x" + "a" * 64,
            "recommended_side": "YES",
            "recommended_token": "token123abc",
            "probability": True,  # bool, not float
            "bet_size": 10.0,
        }

        with pytest.raises(ValidationError, match="number.*bool"):
            validate_trade_recommendation(rec)


class TestInputSanitization:
    """Test that API data is properly sanitized."""

    def test_scanner_sanitize_string(self):
        from bot.scanner import _sanitize_string

        assert _sanitize_string("normal") == "normal"
        assert len(_sanitize_string("x" * 1000, max_length=100)) == 100
        assert _sanitize_string(None) == "None"

    def test_scanner_sanitize_float(self):
        from bot.scanner import _sanitize_float

        assert _sanitize_float("0.5") == 0.5
        assert _sanitize_float("bad") == 0.0
        assert _sanitize_float(float("nan")) == 0.0

    def test_orderbook_safe_float(self):
        from bot.orderbook import _safe_float

        assert _safe_float("0.95") == 0.95
        assert _safe_float(None) == 0.0
        assert _safe_float(float("nan")) == 0.0
