"""
Static configuration for the BTC alert bot.

Everything in this file is meant to be edited by hand WITHOUT touching the bot
logic in ``main.py``. Secrets (token, chat id) live in the ``.env`` file and are
loaded separately via :mod:`settings` / ``python-dotenv``.

Edit:
  * PRICE_LEVELS_DOWN / PRICE_LEVELS_UP  -> the price levels you want alerts on
  * FOMC_MEETINGS                        -> the FOMC decision dates
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# PRICE LEVELS (USD)
# ---------------------------------------------------------------------------
# DOWN levels: fire when the price crosses the level moving DOWN.
# UP levels:   fire when the price crosses the level moving UP.
# Each level fires once per crossing and re-arms when price moves back across it.
PRICE_LEVELS_DOWN = [61000, 60000, 59000]
PRICE_LEVELS_UP = [63000, 64000, 65000, 66000]

# ---------------------------------------------------------------------------
# FOMC MEETINGS (2026)
# ---------------------------------------------------------------------------
# The decision is published at 14:00 US Eastern Time on the second meeting day.
# ``dot_plot=True`` marks meetings that also publish the Summary of Economic
# Projections (the "dot-plot"), which tend to move markets more.
#
# Each entry: (YYYY-MM-DD of the decision day, dot_plot: bool)
FOMC_MEETINGS = [
    ("2026-06-17", True),
    ("2026-07-29", False),
    ("2026-09-16", True),
    ("2026-10-28", False),
    ("2026-12-09", True),
]

# Time of day (US Eastern) at which the FOMC decision is published.
FOMC_DECISION_HOUR_ET = 14
FOMC_DECISION_MINUTE_ET = 0

# US Eastern timezone identifier (handles EST/EDT automatically via zoneinfo).
EASTERN_TZ = "America/New_York"

# ---------------------------------------------------------------------------
# FILE / NETWORK
# ---------------------------------------------------------------------------
STATE_FILE = "state.json"

# How long to keep price-history points (minutes). Must be >= 120 so the
# 1-hour volatility window always has data on both ends.
PRICE_HISTORY_WINDOW_MINUTES = 120

# Window (minutes) used as the "1 hour ago" reference for volatility.
VOLATILITY_LOOKBACK_MINUTES = 60

# How far the matched "1 hour ago" point may deviate from exactly 60 minutes
# and still be used (avoids false volatility alerts when history is too sparse).
VOLATILITY_MATCH_TOLERANCE_MINUTES = 20

# FOMC reminders are cheap (no network) but should not run every single poll.
FOMC_CHECK_INTERVAL_MINUTES = 5

# When the daily ETF fetch fails, retry no more often than this (minutes),
# instead of hammering the source on every poll for the rest of the day.
ETF_RETRY_MINUTES = 60

# HTTP request timeout (seconds) for all outbound calls.
HTTP_TIMEOUT_SECONDS = 15

# API endpoints.
BINANCE_PRICE_URL = "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"
COINGECKO_PRICE_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids=bitcoin&vs_currencies=usd"
)
FARSIDE_ETF_URL = "https://farside.co.uk/btc/"
