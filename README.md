# BTC Alert Telegram Bot

A small, dependency-light Python 3 bot that monitors the Bitcoin price and sends
you Telegram alerts for:

1. **Price-level crossings** — fires once per crossing, auto re-arms.
2. **Fixed $-step moves** — an alert every `$500` up/down move (configurable).
3. **1-hour volatility spikes** — with a configurable cooldown.
4. **FOMC meeting reminders** — 24h and 2h before each decision.
5. **Spot BTC-ETF daily net-flow reversals** — via a swappable data provider.
6. **Buy/sell volume spikes** — surges in buying or selling volume (Binance).
7. **Large-fund / MicroStrategy holdings changes** — alerts when a tracked fund
   buys or sells BTC (swappable data provider).

Every alert is stamped with the **date and time** (in the timezone set by
`ALERT_TIMEZONE`, default `Europe/Moscow`), and where a **key player** drives the
move (a fund, or the dominant ETF issuer of the day) it is named in parentheses.

All alert text is in Russian. The bot runs as a single process with one main
loop and persists everything to `state.json`, so it survives restarts and never
re-fires an already-fired event.

---

## Files

| File              | Purpose                                                        |
| ----------------- | ------------------------------------------------------------- |
| `main.py`         | Main loop and all alert logic.                                 |
| `config.py`       | Editable static config: price levels, step, FOMC, funds.      |
| `settings.py`     | Loads secrets/tunables from `.env` (via `python-dotenv`).     |
| `etf_flows.py`    | Swappable ETF net-flow provider (default: Farside Investors).  |
| `volume.py`       | Buy/sell volume provider (Binance klines).                     |
| `treasuries.py`   | Swappable fund-holdings provider (default: bitcointreasuries). |
| `requirements.txt`| Python dependencies.                                           |
| `.env.example`    | Template for your `.env` (chat id already filled in).         |
| `.gitignore`      | Excludes `.env` and `state.json`.                             |

---

## 1. Create a Telegram bot and get the token

1. Open Telegram and start a chat with [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the prompts (choose a name and a username ending in
   `bot`).
3. BotFather replies with an **HTTP API token** that looks like
   `123456789:AAExxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`.
4. **Important:** open a chat with your new bot and press **Start** (send any
   message), otherwise Telegram will not let the bot message you.

Your chat id is already configured: **`TELEGRAM_CHAT_ID = 226303129`** — you do
not need to change it.

---

## 2. Install and configure

```bash
# (recommended) create a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# install dependencies
pip install -r requirements.txt

# create your .env from the template
cp .env.example .env
```

Then edit `.env` and paste your bot token into `TELEGRAM_BOT_TOKEN`. The chat id
is already set.

---

## 3. Run

```bash
python main.py
```

On launch you should receive a test message in Telegram:

> ✅ Бот запущен, мониторю BTC. Текущая цена: $61 000

If you do **not** receive it, double-check the token and that you pressed
**Start** in the chat with your bot.

---

## 4. Run it in the background

### Option A — `nohup` (quick)

```bash
nohup python main.py > bot.log 2>&1 &
```

- Logs go to `bot.log`.
- Stop it with `pkill -f main.py` (or find the PID via `ps aux | grep main.py`).

### Option B — `systemd` (recommended for servers)

Create `/etc/systemd/system/btcbot.service` (adjust the paths and `User`):

```ini
[Unit]
Description=BTC Alert Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/btcbot
# Use the venv interpreter if you created one:
ExecStart=/home/ubuntu/btcbot/.venv/bin/python /home/ubuntu/btcbot/main.py
Restart=always
RestartSec=10
# Optional hardening:
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

Enable and start it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now btcbot
sudo systemctl status btcbot      # check it is running
journalctl -u btcbot -f           # follow the logs
```

---

## 5. Customizing

### Price levels

Edit `config.py`:

```python
PRICE_LEVELS_DOWN = [61000, 60000, 59000]
PRICE_LEVELS_UP   = [63000, 64000, 65000, 66000]
```

### Fixed $-step alert

Edit `config.py` (`PRICE_STEP_USD = 500`). You get an alert on every full step
up or down. It uses full-step hysteresis, so it never spams when the price
wobbles around a boundary. Set it to `0` to disable.

### Buy/sell volume spikes

Edit `.env`:

```ini
VOLUME_THRESHOLD_PCT=50.0          # % above the baseline average to alert
VOLUME_CHECK_INTERVAL_MINUTES=15   # how often to check
```

The baseline window and candle size live in `config.py`
(`VOLUME_LOOKBACK_CANDLES`, `VOLUME_KLINE_INTERVAL`).

### Large funds / MicroStrategy

Edit `TREASURY_COMPANIES` in `config.py` to add/remove tracked holders (use the
bitcointreasuries.net public-company slug), and set the daily check hour in
`.env` (`TREASURY_CHECK_HOUR_ET`):

```python
TREASURY_COMPANIES = [
    ("MicroStrategy (Strategy)", "strategy"),
    # ("Marathon (MARA)", "marathon-digital-holdings"),
]
```

### Volatility threshold / cooldown / poll interval

Edit `.env`:

```ini
POLL_INTERVAL_SECONDS=60
VOLATILITY_THRESHOLD_PCT=3.0
VOLATILITY_COOLDOWN_MINUTES=60
```

### Alert timezone (date/time stamp)

Every alert ends with a line like `🕒 09.06.2026, 14:05:33 (MSK)`. Set the zone
in `.env`:

```ini
ALERT_TIMEZONE=Europe/Moscow
```

### FOMC dates

Edit `FOMC_MEETINGS` in `config.py` (date of the decision day + whether a
dot-plot / SEP is published). Times are interpreted as 14:00 US Eastern and
converted to UTC automatically:

```python
FOMC_MEETINGS = [
    ("2026-06-17", True),
    ("2026-07-29", False),
    # ...
]
```

### ETF flow check

Edit `.env`:

```ini
ETF_CHECK_HOUR_ET=22     # run once per day after this ET hour
ETF_STREAK_DAYS=3        # consecutive same-direction days before a reversal
```

---

## Important notes about ETF flow data

- ETF flow data is **daily**, not real-time. The bot checks at most once per day
  (after `ETF_CHECK_HOUR_ET`, US Eastern).
- The default source is **[Farside Investors](https://farside.co.uk/btc/)**,
  which is scraped from HTML. If Farside changes its page layout, the parser may
  return no data — the error is **logged and the bot keeps running** (it never
  crashes). You may then need to update the parser in `etf_flows.py`.
- The provider is intentionally isolated behind a single function,
  `get_etf_net_flow()`, so you can later swap in another source (e.g. SoSoValue
  or CoinGlass) **without touching the bot logic**.

## Important notes about volume and fund-holdings data

- **Buy/sell volume** comes from **Binance klines** (buy = taker-buy base volume,
  sell = total − buy). It requires Binance to be reachable from your server; if
  Binance is blocked in your region the check is skipped (there is no buy/sell
  split on the CoinGecko fallback). The price feed itself still falls back to
  CoinGecko.
- **Fund holdings** (MicroStrategy/Strategy, etc.) are scraped **daily** from
  bitcointreasuries.net. Holdings update only when a company discloses a trade,
  so alerts are infrequent. If the page layout changes, the entry is logged and
  skipped — the bot keeps running — and the provider (`treasuries.py`) can be
  swapped for an API without touching the logic.

---

## How state works

All runtime state lives in `state.json` (git-ignored):

- `last_price` and a 2-hour `price_history` (for level + volatility checks)
- `last_volatility_alert` (cooldown)
- `fired_fomc` (so each reminder fires once)
- `levels` (per-level armed/disarmed status)
- `step_ref` (anchor for the fixed $-step alerts)
- `etf` (recent daily flow signs + reported reversals + last check date)
- `volume` (last-alerted candle per direction + last check time)
- `treasuries` (last known holdings per fund + last check date)

Delete `state.json` to reset the bot to a clean slate.
