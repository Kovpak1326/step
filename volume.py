"""
Buy/sell volume provider (Binance klines).

Exposes ``get_recent_candles(interval, limit)`` which returns a list of CLOSED
candles with their total / taker-buy / derived-sell base volumes, or ``None`` on
any failure. It must never raise.

Binance kline array layout (index -> meaning):
    0 open time (ms)        5 volume (base)        9 taker buy base volume
We compute: buy  = taker_buy_base_volume
            sell = volume - buy

There is no buy/sell split on the CoinGecko fallback, so this feature simply
reports ``None`` (and the bot skips the check) when Binance is unreachable.
"""

from __future__ import annotations

import logging

import requests

import config

logger = logging.getLogger("btcbot.volume")


def get_recent_candles(interval: str | None = None, limit: int | None = None):
    """Return a list of closed candles (oldest first) or None on failure.

    Each candle is a dict: ``{"open_time": int, "total": float,
    "buy": float, "sell": float}``. The most recent (still-forming) candle from
    Binance is dropped so callers only see completed candles.
    """
    interval = interval or config.VOLUME_KLINE_INTERVAL
    # +2: one extra for the in-progress candle we drop, one for headroom.
    limit = (limit or config.VOLUME_LOOKBACK_CANDLES) + 2
    try:
        resp = requests.get(
            config.BINANCE_KLINES_URL,
            params={"symbol": "BTCUSDT", "interval": interval, "limit": limit},
            timeout=config.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        raw = resp.json()
    except Exception as exc:  # noqa: BLE001 - provider must never crash the bot
        logger.error("Volume (klines) fetch failed: %s", exc)
        return None

    if not isinstance(raw, list) or len(raw) < 2:
        logger.error("Volume: unexpected klines payload.")
        return None

    candles = []
    # Drop the last (in-progress) candle.
    for row in raw[:-1]:
        try:
            open_time = int(row[0])
            total = float(row[5])
            buy = float(row[9])
            sell = max(0.0, total - buy)
            candles.append(
                {"open_time": open_time, "total": total, "buy": buy, "sell": sell}
            )
        except (IndexError, ValueError, TypeError) as exc:
            logger.warning("Volume: skipping malformed candle (%s).", exc)
            continue

    if not candles:
        logger.error("Volume: no usable candles parsed.")
        return None
    return candles
