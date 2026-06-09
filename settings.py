"""
Environment-driven settings.

All secrets and tunables live in the ``.env`` file and are loaded here with
``python-dotenv``. Never hardcode secrets in source files. See ``.env.example``
for the full list of supported keys.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

# Load .env from the current working directory (and parent dirs) if present.
load_dotenv()


def _get_str(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name, default)
    if value is not None:
        value = value.strip()
    return value or default


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


# --- Telegram -------------------------------------------------------------
TELEGRAM_BOT_TOKEN = _get_str("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _get_str("TELEGRAM_CHAT_ID", "226303129")

# --- Polling / volatility -------------------------------------------------
POLL_INTERVAL_SECONDS = _get_int("POLL_INTERVAL_SECONDS", 60)
VOLATILITY_THRESHOLD_PCT = _get_float("VOLATILITY_THRESHOLD_PCT", 3.0)
VOLATILITY_COOLDOWN_MINUTES = _get_int("VOLATILITY_COOLDOWN_MINUTES", 60)

# --- ETF flow checks ------------------------------------------------------
ETF_CHECK_HOUR_ET = _get_int("ETF_CHECK_HOUR_ET", 22)
ETF_STREAK_DAYS = _get_int("ETF_STREAK_DAYS", 3)


def validate() -> list[str]:
    """Return a list of human-readable problems with the current config."""
    problems: list[str] = []
    if not TELEGRAM_BOT_TOKEN:
        problems.append("TELEGRAM_BOT_TOKEN is not set (fill it in .env).")
    if not TELEGRAM_CHAT_ID:
        problems.append("TELEGRAM_CHAT_ID is not set.")
    if POLL_INTERVAL_SECONDS <= 0:
        problems.append("POLL_INTERVAL_SECONDS must be > 0.")
    return problems
