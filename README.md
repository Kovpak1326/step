# BTC Alert Telegram Bot

A small, dependency-light Python 3 bot that monitors the Bitcoin price and sends
you Telegram alerts for:

1. **Price-level crossings** — fires once per crossing, auto re-arms.
2. **1-hour volatility spikes** — with a configurable cooldown.
3. **FOMC meeting reminders** — 24h and 2h before each decision.
4. **Spot BTC-ETF daily net-flow reversals** — via a swappable data provider.

All alert text is in Russian. The bot runs as a single process with one main
loop and persists everything to `state.json`, so it survives restarts and never
re-fires an already-fired event.

---

## Files

| File              | Purpose                                                        |
| ----------------- | ------------------------------------------------------------- |
| `main.py`         | Main loop and all alert logic.                                 |
| `config.py`       | Editable static config: price levels, FOMC dates, endpoints.  |
| `settings.py`     | Loads secrets/tunables from `.env` (via `python-dotenv`).     |
| `etf_flows.py`    | Swappable ETF net-flow provider (default: Farside Investors).  |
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

### Volatility threshold / cooldown / poll interval

Edit `.env`:

```ini
POLL_INTERVAL_SECONDS=60
VOLATILITY_THRESHOLD_PCT=3.0
VOLATILITY_COOLDOWN_MINUTES=60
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

---

## How state works

All runtime state lives in `state.json` (git-ignored):

- `last_price` and a 2-hour `price_history` (for level + volatility checks)
- `last_volatility_alert` (cooldown)
- `fired_fomc` (so each reminder fires once)
- `levels` (per-level armed/disarmed status)
- `etf` (recent daily flow signs + reported reversals + last check date)

Delete `state.json` to reset the bot to a clean slate.
