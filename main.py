"""
BTC alert Telegram bot.

A single-process bot that polls the Bitcoin price and sends Telegram alerts for:
  1. Price-level crossings (fire once per crossing, auto re-arm)
  2. 1-hour volatility spikes (with cooldown)
  3. FOMC meeting reminders (24h and 2h before each decision)
  4. Spot BTC-ETF daily net-flow reversals

All tunables live in ``.env`` (see ``settings.py``) and ``config.py``. State is
persisted to ``state.json`` so the bot survives restarts and never re-fires an
already-fired event.

Run:  python main.py
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import config
import etf_flows
import settings
import treasuries
import volume

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("btcbot")


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------
def fmt_money(value: float) -> str:
    """Format a USD amount with a space as the thousands separator.

    The amount is rounded to whole dollars, e.g. ``61000.4 -> '61 000'``.
    The sign is dropped; callers add explicit '+'/'−' where needed.
    """
    return f"{abs(round(value)):,}".replace(",", "\u00a0")


def fmt_pct_signed(value: float) -> str:
    """Format a percentage with explicit sign, e.g. ``+3.2%`` / ``−4.1%``."""
    sign = "+" if value >= 0 else "\u2212"  # U+2212 MINUS SIGN
    return f"{sign}{abs(value):.1f}%"


def fmt_btc(value: float) -> str:
    """Format a BTC amount with a space thousands separator (rounded)."""
    return f"{abs(round(value)):,}".replace(",", "\u00a0")


def fmt_timestamp(dt: datetime) -> str:
    """Render a UTC datetime in the configured alert timezone.

    Example: ``09.06.2026, 14:05:33 (MSK)``. Falls back to UTC on a bad tz.
    """
    try:
        tz = ZoneInfo(settings.ALERT_TIMEZONE)
    except Exception:  # noqa: BLE001 - never fail an alert over a bad tz name
        tz = timezone.utc
    local = dt.astimezone(tz)
    label = local.tzname() or "UTC"
    return f"{local.strftime('%d.%m.%Y, %H:%M:%S')} ({label})"


def _with_timestamp(text: str) -> str:
    """Append the current date/time line to an alert message."""
    return f"{text}\n🕒 {fmt_timestamp(now_utc())}"


# ---------------------------------------------------------------------------
# State persistence
# ---------------------------------------------------------------------------
def _default_state() -> dict:
    return {
        "last_price": None,
        "price_history": [],          # list of [iso_utc, price]
        "last_volatility_alert": None,  # iso_utc or None
        "fired_fomc": [],             # e.g. "2026-06-17:24h"
        "levels": {},                 # e.g. {"down_61000": true}
        "step_ref": None,             # anchor price for $-step alerts
        "etf": {
            "last_checked_et_date": None,
            "last_attempt_utc": None,
            "recent_signs": [],       # oldest first, values in {-1, 0, 1}
            "reported": [],           # e.g. "2026-06-09:up"
        },
        "volume": {
            "last_checked_utc": None,
            "last_attempt_utc": None,
            "last_buy_alert_open": None,   # candle open_time we last alerted on
            "last_sell_alert_open": None,
        },
        "treasuries": {
            "last_checked_et_date": None,
            "last_attempt_utc": None,
            "holdings": {},           # display_name -> last known BTC holdings
        },
        "fomc_last_checked_utc": None,
    }


def load_state() -> dict:
    if not os.path.exists(config.STATE_FILE):
        return _default_state()
    try:
        with open(config.STATE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        logger.error("Failed to read %s (%s); starting fresh.", config.STATE_FILE, exc)
        return _default_state()

    # Merge onto defaults so missing keys (e.g. after upgrades) are filled in.
    defaults = _default_state()
    state = defaults.copy()
    state.update(data)
    # Deep-merge the nested dicts so new sub-keys survive upgrades.
    for key in ("etf", "volume", "treasuries"):
        merged = defaults[key].copy()
        merged.update(state.get(key) or {})
        state[key] = merged
    return state


def save_state(state: dict) -> None:
    tmp_path = config.STATE_FILE + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, config.STATE_FILE)
    except OSError as exc:
        logger.error("Failed to write %s: %s", config.STATE_FILE, exc)


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# Price source
# ---------------------------------------------------------------------------
def _get_price_binance() -> float | None:
    resp = requests.get(config.BINANCE_PRICE_URL, timeout=config.HTTP_TIMEOUT_SECONDS)
    resp.raise_for_status()
    return float(resp.json()["price"])


def _get_price_coingecko() -> float | None:
    resp = requests.get(config.COINGECKO_PRICE_URL, timeout=config.HTTP_TIMEOUT_SECONDS)
    resp.raise_for_status()
    return float(resp.json()["bitcoin"]["usd"])


def get_price() -> float | None:
    """Return the current BTC/USD price, trying Binance then CoinGecko."""
    try:
        return _get_price_binance()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Binance price fetch failed (%s); trying CoinGecko.", exc)
    try:
        return _get_price_coingecko()
    except Exception as exc:  # noqa: BLE001
        logger.error("CoinGecko price fetch failed (%s).", exc)
    return None


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
def send_telegram_message(text: str) -> bool:
    """Send a message via the Telegram Bot HTTP API. Returns success bool."""
    token = settings.TELEGRAM_BOT_TOKEN
    chat_id = settings.TELEGRAM_CHAT_ID
    if not token or not chat_id:
        logger.error("Cannot send Telegram message: token or chat_id missing.")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            url,
            data={"chat_id": chat_id, "text": text},
            timeout=config.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Telegram send failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
# ALERT 1 — price levels (crossing-based, fire once per crossing)
# ---------------------------------------------------------------------------
def check_price_levels(state: dict, current_price: float) -> list[str]:
    """Detect level crossings vs ``last_price``; return alert messages.

    Each level fires once per crossing and re-arms automatically when the price
    moves back across it. ``state['levels']`` tracks per-level armed status.
    """
    last_price = state.get("last_price")
    armed: dict = state.setdefault("levels", {})
    alerts: list[str] = []

    # When a level has no stored armed state yet, infer it from the previous
    # price (or the current price on the very first poll).
    prev_price = last_price if last_price is not None else current_price

    for level in config.PRICE_LEVELS_DOWN:
        key = f"down_{level}"
        is_armed = armed.get(key, prev_price > level)
        crossed = (
            last_price is not None
            and last_price > level
            and current_price <= level
        )
        if crossed and is_armed:
            alerts.append(
                f"🔻 BTC пробил вниз ${fmt_money(level)}. "
                f"Текущая цена: ${fmt_money(current_price)}"
            )
            armed[key] = False
        if current_price > level:
            armed[key] = True  # re-arm once price is back above the level

    for level in config.PRICE_LEVELS_UP:
        key = f"up_{level}"
        is_armed = armed.get(key, prev_price < level)
        crossed = (
            last_price is not None
            and last_price < level
            and current_price >= level
        )
        if crossed and is_armed:
            alerts.append(
                f"🟢 BTC пробил вверх ${fmt_money(level)}. "
                f"Текущая цена: ${fmt_money(current_price)}"
            )
            armed[key] = False
        if current_price < level:
            armed[key] = True  # re-arm once price is back below the level

    state["last_price"] = current_price
    return alerts


# ---------------------------------------------------------------------------
# ALERT 1b — fixed $-step moves (e.g. every $500 up/down)
# ---------------------------------------------------------------------------
def check_price_step(state: dict, current_price: float) -> list[str]:
    """Alert on every full PRICE_STEP_USD move from the last anchor.

    Uses full-step hysteresis: the anchor only advances after a step fires, so
    small oscillations around a boundary never spam.
    """
    step = config.PRICE_STEP_USD
    if not step or step <= 0:
        return []

    anchor = state.get("step_ref")
    if anchor is None:
        state["step_ref"] = current_price
        return []

    diff = current_price - anchor
    if abs(diff) < step:
        return []

    steps = int(abs(diff) // step)
    delta = steps * step
    if diff > 0:
        msg = (
            f"🟢 BTC вырос на ${fmt_money(delta)}. "
            f"Текущая цена: ${fmt_money(current_price)}"
        )
        state["step_ref"] = anchor + delta
    else:
        msg = (
            f"🔻 BTC упал на ${fmt_money(delta)}. "
            f"Текущая цена: ${fmt_money(current_price)}"
        )
        state["step_ref"] = anchor - delta
    return [msg]


# ---------------------------------------------------------------------------
# ALERT 2 — 1-hour volatility
# ---------------------------------------------------------------------------
def _prune_history(state: dict, now: datetime) -> None:
    cutoff = now - timedelta(minutes=config.PRICE_HISTORY_WINDOW_MINUTES)
    history = state.get("price_history", [])
    pruned = []
    for ts, price in history:
        dt = _parse_iso(ts)
        if dt is not None and dt >= cutoff:
            pruned.append([ts, price])
    state["price_history"] = pruned


def check_volatility(state: dict, current_price: float, now: datetime) -> list[str]:
    """Compare current price with the price ~1h ago; alert on big moves."""
    # Record current point first.
    state.setdefault("price_history", []).append([now.isoformat(), current_price])
    _prune_history(state, now)

    target = now - timedelta(minutes=config.VOLATILITY_LOOKBACK_MINUTES)
    best = None
    best_dt = None
    best_gap = None
    for ts, price in state["price_history"]:
        dt = _parse_iso(ts)
        if dt is None:
            continue
        gap = abs((dt - target).total_seconds())
        if best_gap is None or gap < best_gap:
            best_gap = gap
            best = price
            best_dt = dt

    if best is None or best_dt is None:
        return []

    # Require the matched point to be reasonably close to the 60-minute mark.
    age_minutes = (now - best_dt).total_seconds() / 60.0
    if abs(age_minutes - config.VOLATILITY_LOOKBACK_MINUTES) > config.VOLATILITY_MATCH_TOLERANCE_MINUTES:
        return []
    if best <= 0:
        return []

    change_pct = (current_price - best) / best * 100.0
    if abs(change_pct) < settings.VOLATILITY_THRESHOLD_PCT:
        return []

    # Cooldown.
    last_alert = _parse_iso(state.get("last_volatility_alert"))
    if last_alert is not None:
        elapsed_min = (now - last_alert).total_seconds() / 60.0
        if elapsed_min < settings.VOLATILITY_COOLDOWN_MINUTES:
            return []

    state["last_volatility_alert"] = now.isoformat()
    msg = (
        f"⚡ Резкое движение: BTC {fmt_pct_signed(change_pct)} за час. "
        f"${fmt_money(best)} → ${fmt_money(current_price)}"
    )
    return [msg]


# ---------------------------------------------------------------------------
# ALERT 3 — FOMC reminders
# ---------------------------------------------------------------------------
def _fomc_decision_utc(date_str: str) -> datetime | None:
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        logger.error("Invalid FOMC date in config: %s", date_str)
        return None
    et = ZoneInfo(config.EASTERN_TZ)
    decision_et = datetime(
        d.year, d.month, d.day,
        config.FOMC_DECISION_HOUR_ET, config.FOMC_DECISION_MINUTE_ET,
        tzinfo=et,
    )
    return decision_et.astimezone(timezone.utc)


def check_fomc(state: dict, now: datetime) -> list[str]:
    """Fire 24h / 2h FOMC reminders, each only once (tracked in state)."""
    fired: list = state.setdefault("fired_fomc", [])
    alerts: list[str] = []

    for date_str, dot_plot in config.FOMC_MEETINGS:
        decision = _fomc_decision_utc(date_str)
        if decision is None:
            continue

        # 24-hour reminder.
        key_24 = f"{date_str}:24h"
        if key_24 not in fired:
            window_start = decision - timedelta(hours=24)
            if window_start <= now < decision:
                msg = (
                    f"🏛 Завтра решение FOMC ({date_str}). "
                    f"Следи за тоном и dot-plot, не за самой ставкой."
                )
                if dot_plot:
                    msg += (
                        " На этом заседании публикуются прогнозы (dot-plot) "
                        "— повышенная важность."
                    )
                alerts.append(msg)
                fired.append(key_24)

        # 2-hour reminder.
        key_2 = f"{date_str}:2h"
        if key_2 not in fired:
            window_start = decision - timedelta(hours=2)
            if window_start <= now < decision:
                alerts.append(
                    "🏛 Через 2 часа решение FOMC. "
                    "Возможна повышенная волатильность."
                )
                fired.append(key_2)

    return alerts


# ---------------------------------------------------------------------------
# ALERT 4 — spot BTC-ETF flow reversal (daily)
# ---------------------------------------------------------------------------
def check_etf_flows(state: dict, now: datetime) -> list[str]:
    """Once per day after the configured ET hour, check for a flow reversal."""
    et = ZoneInfo(config.EASTERN_TZ)
    now_et = now.astimezone(et)
    today_et = now_et.date().isoformat()

    etf_state = state.setdefault("etf", _default_state()["etf"])

    if now_et.hour < settings.ETF_CHECK_HOUR_ET:
        return []
    if etf_state.get("last_checked_et_date") == today_et:
        return []

    # Bound retries on failure so we don't hammer the source.
    last_attempt = _parse_iso(etf_state.get("last_attempt_utc"))
    if last_attempt is not None:
        if (now - last_attempt).total_seconds() / 60.0 < config.ETF_RETRY_MINUTES:
            return []
    etf_state["last_attempt_utc"] = now.isoformat()

    details = etf_flows.get_etf_flow_details()
    if details is None or details.get("total_usd") is None:
        logger.warning("ETF net flow unavailable; will retry later.")
        return []

    net_flow = details["total_usd"]
    by_issuer = details.get("by_issuer") or {}

    # Success: this counts as today's check.
    etf_state["last_checked_et_date"] = today_et

    today_sign = 0
    if net_flow > 0:
        today_sign = 1
    elif net_flow < 0:
        today_sign = -1

    recent: list = etf_state.setdefault("recent_signs", [])
    streak = settings.ETF_STREAK_DAYS
    prev_signs = recent[-streak:] if streak > 0 else []

    def _key_player(direction: int) -> str:
        """Name the issuer that contributed most in ``direction`` (+1/-1)."""
        if not by_issuer:
            return ""
        if direction > 0:
            name, value = max(by_issuer.items(), key=lambda kv: kv[1])
            if value <= 0:
                return ""
            return f" (ключевой игрок: {name}, +${fmt_money(value)})"
        name, value = min(by_issuer.items(), key=lambda kv: kv[1])
        if value >= 0:
            return ""
        return f" (ключевой игрок: {name}, \u2212${fmt_money(value)})"

    alerts: list[str] = []
    reported: list = etf_state.setdefault("reported", [])
    if len(prev_signs) >= streak and streak > 0:
        all_out = all(s < 0 for s in prev_signs)
        all_in = all(s > 0 for s in prev_signs)
        if all_out and today_sign > 0:
            key = f"{today_et}:up"
            if key not in reported:
                alerts.append(
                    "🟢 Разворот потоков ETF: первый приток после серии оттоков. "
                    f"Чистый поток за день: +${fmt_money(net_flow)}"
                    f"{_key_player(1)}"
                )
                reported.append(key)
        elif all_in and today_sign < 0:
            key = f"{today_et}:down"
            if key not in reported:
                alerts.append(
                    "🔻 Разворот потоков ETF: первый отток после серии притоков. "
                    f"Чистый поток за день: \u2212${fmt_money(net_flow)}"
                    f"{_key_player(-1)}"
                )
                reported.append(key)

    recent.append(today_sign)
    # Keep a small rolling window.
    max_keep = max(streak + 5, 10)
    if len(recent) > max_keep:
        etf_state["recent_signs"] = recent[-max_keep:]
    if len(reported) > 50:
        etf_state["reported"] = reported[-50:]

    return alerts


# ---------------------------------------------------------------------------
# ALERT 5 — buy/sell volume spikes
# ---------------------------------------------------------------------------
def check_volume(state: dict, now: datetime) -> list[str]:
    """Alert when the latest closed candle's buy or sell volume spikes.

    Runs on its own cadence; compares the latest closed candle against the
    average of the previous ``VOLUME_LOOKBACK_CANDLES`` candles. Each candle is
    alerted on at most once per direction.
    """
    vol_state = state.setdefault("volume", _default_state()["volume"])

    last_checked = _parse_iso(vol_state.get("last_checked_utc"))
    if last_checked is not None:
        elapsed = (now - last_checked).total_seconds() / 60.0
        if elapsed < settings.VOLUME_CHECK_INTERVAL_MINUTES:
            return []

    # Bound retries on failure so we don't hammer the source.
    last_attempt = _parse_iso(vol_state.get("last_attempt_utc"))
    if last_attempt is not None:
        if (now - last_attempt).total_seconds() / 60.0 < config.VOLUME_RETRY_MINUTES:
            return []
    vol_state["last_attempt_utc"] = now.isoformat()

    candles = volume.get_recent_candles()
    if not candles or len(candles) < 2:
        logger.warning("Volume data unavailable; will retry later.")
        return []

    vol_state["last_checked_utc"] = now.isoformat()

    latest = candles[-1]
    baseline = candles[-(config.VOLUME_LOOKBACK_CANDLES + 1):-1]
    if not baseline:
        baseline = candles[:-1]
    if not baseline:
        return []

    avg_buy = sum(c["buy"] for c in baseline) / len(baseline)
    avg_sell = sum(c["sell"] for c in baseline) / len(baseline)
    threshold = settings.VOLUME_THRESHOLD_PCT

    alerts: list[str] = []

    # Buy-side spike.
    if (
        latest["buy"] >= config.VOLUME_MIN_BTC
        and avg_buy > 0
        and vol_state.get("last_buy_alert_open") != latest["open_time"]
    ):
        change = (latest["buy"] - avg_buy) / avg_buy * 100.0
        if change >= threshold:
            alerts.append(
                f"📈 Резкий рост объёма ПОКУПОК: {fmt_pct_signed(change)} к среднему. "
                f"За {config.VOLUME_KLINE_INTERVAL}: {fmt_btc(latest['buy'])} BTC "
                f"(обычно ~{fmt_btc(avg_buy)} BTC)."
            )
            vol_state["last_buy_alert_open"] = latest["open_time"]

    # Sell-side spike.
    if (
        latest["sell"] >= config.VOLUME_MIN_BTC
        and avg_sell > 0
        and vol_state.get("last_sell_alert_open") != latest["open_time"]
    ):
        change = (latest["sell"] - avg_sell) / avg_sell * 100.0
        if change >= threshold:
            alerts.append(
                f"📉 Резкий рост объёма ПРОДАЖ: {fmt_pct_signed(change)} к среднему. "
                f"За {config.VOLUME_KLINE_INTERVAL}: {fmt_btc(latest['sell'])} BTC "
                f"(обычно ~{fmt_btc(avg_sell)} BTC)."
            )
            vol_state["last_sell_alert_open"] = latest["open_time"]

    return alerts


# ---------------------------------------------------------------------------
# ALERT 6 — large fund / MicroStrategy holdings changes
# ---------------------------------------------------------------------------
def check_treasuries(state: dict, now: datetime) -> list[str]:
    """Alert when a tracked fund's BTC holdings change (buy/sell)."""
    tre_state = state.setdefault("treasuries", _default_state()["treasuries"])

    et = ZoneInfo(config.EASTERN_TZ)
    now_et = now.astimezone(et)
    today_et = now_et.date().isoformat()

    if now_et.hour < settings.TREASURY_CHECK_HOUR_ET:
        return []
    if tre_state.get("last_checked_et_date") == today_et:
        return []

    last_attempt = _parse_iso(tre_state.get("last_attempt_utc"))
    if last_attempt is not None:
        if (now - last_attempt).total_seconds() / 60.0 < config.TREASURY_RETRY_MINUTES:
            return []
    tre_state["last_attempt_utc"] = now.isoformat()

    holdings = treasuries.get_holdings()
    if not holdings:
        logger.warning("Treasury holdings unavailable; will retry later.")
        return []

    tre_state["last_checked_et_date"] = today_et

    known: dict = tre_state.setdefault("holdings", {})
    alerts: list[str] = []
    for name, current in holdings.items():
        previous = known.get(name)
        known[name] = current  # always record the latest figure
        if previous is None:
            continue  # first observation: set a baseline, no alert
        delta = current - previous
        if abs(delta) < config.TREASURY_MIN_BTC_CHANGE:
            continue
        if delta > 0:
            alerts.append(
                f"🟩 Крупный фонд докупил BTC ({name}): +{fmt_btc(delta)} BTC. "
                f"Всего: {fmt_btc(current)} BTC."
            )
        else:
            alerts.append(
                f"🟥 Крупный фонд продал BTC ({name}): \u2212{fmt_btc(delta)} BTC. "
                f"Всего: {fmt_btc(current)} BTC."
            )

    return alerts


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------
def _dispatch(alerts: list[str]) -> None:
    for msg in alerts:
        logger.info("ALERT: %s", msg)
        send_telegram_message(_with_timestamp(msg))


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
def run_once(state: dict) -> None:
    """Run a single poll iteration: price checks + cadence-gated checks."""
    now = now_utc()
    price = get_price()
    if price is None:
        logger.warning("No price this cycle; skipping checks.")
        return

    logger.info("Current BTC price: $%s", fmt_money(price))

    # Price-based checks (every poll).
    step_alerts = check_price_step(state, price)
    level_alerts = check_price_levels(state, price)
    vol_alerts = check_volatility(state, price, now)

    # Volume spikes (own cadence).
    volume_alerts = check_volume(state, now)

    # FOMC check on its own cadence.
    fomc_alerts: list[str] = []
    fomc_last = _parse_iso(state.get("fomc_last_checked_utc"))
    if (
        fomc_last is None
        or (now - fomc_last).total_seconds() / 60.0 >= config.FOMC_CHECK_INTERVAL_MINUTES
    ):
        fomc_alerts = check_fomc(state, now)
        state["fomc_last_checked_utc"] = now.isoformat()

    # ETF check (self-gated to once per day after the ET hour).
    etf_alerts = check_etf_flows(state, now)

    # Treasuries / large-fund holdings (self-gated to once per day).
    treasury_alerts = check_treasuries(state, now)

    _dispatch(
        step_alerts
        + level_alerts
        + vol_alerts
        + volume_alerts
        + fomc_alerts
        + etf_alerts
        + treasury_alerts
    )
    save_state(state)


def main() -> None:
    problems = settings.validate()
    if problems:
        for p in problems:
            logger.error("Config problem: %s", p)
        if not settings.TELEGRAM_BOT_TOKEN:
            logger.error("Refusing to start without TELEGRAM_BOT_TOKEN.")
            return

    state = load_state()

    # Startup test message.
    startup_price = get_price()
    if startup_price is not None:
        send_telegram_message(
            _with_timestamp(
                f"✅ Бот запущен, мониторю BTC. Текущая цена: ${fmt_money(startup_price)}"
            )
        )
        # Seed last_price/history/step anchor so the first poll has a baseline.
        if state.get("last_price") is None:
            state["last_price"] = startup_price
        if state.get("step_ref") is None:
            state["step_ref"] = startup_price
        state.setdefault("price_history", []).append(
            [now_utc().isoformat(), startup_price]
        )
        save_state(state)
    else:
        logger.error("Could not fetch startup price; will keep trying in the loop.")

    logger.info(
        "Bot started. Poll interval: %ss. Volatility: %.1f%% / %smin cooldown.",
        settings.POLL_INTERVAL_SECONDS,
        settings.VOLATILITY_THRESHOLD_PCT,
        settings.VOLATILITY_COOLDOWN_MINUTES,
    )

    while True:
        try:
            run_once(state)
        except Exception as exc:  # noqa: BLE001 - loop must never crash
            logger.exception("Unexpected error in main loop: %s", exc)
        time.sleep(max(1, settings.POLL_INTERVAL_SECONDS))


if __name__ == "__main__":
    main()
