"""
Spot BTC ETF net-flow provider (swappable).

This module is intentionally isolated so the data source can be replaced later
(e.g. SoSoValue / CoinGlass) without touching the bot logic in ``main.py``.

Public contract
---------------
``get_etf_net_flow() -> float | None``
    Returns the most recent trading day's TOTAL net flow across US spot BTC ETFs
    in USD (positive = net inflow, negative = net outflow), or ``None`` on any
    failure. It must never raise.

Default source: Farside Investors (https://farside.co.uk/btc/). Farside reports
flows in millions of USD; we convert to absolute USD. If the page structure
changes, the error is logged and ``None`` is returned so the bot keeps running.
"""

from __future__ import annotations

import logging
import re

import requests
from bs4 import BeautifulSoup

import config

logger = logging.getLogger("btcbot.etf")

_HEADERS = {
    # A real-ish User-Agent reduces the chance of being blocked.
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}


def _parse_flow_value(raw: str) -> float | None:
    """Parse a Farside cell like '(123.4)', '1,234.5', '-', '' into a number.

    Farside wraps negatives in parentheses and uses commas as thousands
    separators. A dash or empty string means "no data". Values are in millions.
    """
    if raw is None:
        return None
    text = raw.strip().replace("\xa0", " ").strip()
    if text in {"", "-", "–", "—"}:
        return None

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    # Strip currency symbols, commas, plus signs.
    text = text.replace(",", "").replace("$", "").replace("+", "").strip()
    if text.startswith("-"):
        negative = True
        text = text[1:].strip()
    if not re.match(r"^\d+(\.\d+)?$", text):
        return None
    value = float(text)
    return -value if negative else value


def _find_total_column_index(header_cells: list[str]) -> int | None:
    for idx, name in enumerate(header_cells):
        if name.strip().lower() == "total":
            return idx
    return None


def _fetch_from_farside() -> float | None:
    """Scrape the latest day's Total net flow (USD) from Farside."""
    resp = requests.get(
        config.FARSIDE_ETF_URL,
        headers=_HEADERS,
        timeout=config.HTTP_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")

    # Find the data table: the one whose header row contains a "Total" column.
    target_table = None
    total_idx = None
    for table in soup.find_all("table"):
        header_row = table.find("tr")
        if header_row is None:
            continue
        header_cells = [
            c.get_text(strip=True) for c in header_row.find_all(["th", "td"])
        ]
        idx = _find_total_column_index(header_cells)
        if idx is not None:
            target_table = table
            total_idx = idx
            break

    if target_table is None or total_idx is None:
        logger.error("Farside: could not locate the 'Total' column in any table.")
        return None

    header_len = len(
        [c for c in target_table.find("tr").find_all(["th", "td"])]
    )

    # Walk data rows from the bottom up; the most recent dated row is last.
    # Skip summary rows like 'Total', 'Average', 'Maximum', 'Minimum'.
    # Data rows may carry an extra leading "date" column that is not present in
    # the header row, so we compute the column offset per row to stay aligned.
    date_re = re.compile(r"^\d{1,2}\s+\w{3}\s+\d{4}$")  # e.g. '06 Jun 2026'
    rows = target_table.find_all("tr")
    for row in reversed(rows):
        cells = [c.get_text(strip=True) for c in row.find_all(["th", "td"])]
        if not cells:
            continue
        # Find the date cell (usually first, but be defensive).
        date_idx = next(
            (i for i, c in enumerate(cells) if date_re.match(c.strip())), None
        )
        if date_idx is None:
            continue
        label = cells[date_idx].strip()

        offset = max(0, len(cells) - header_len)
        candidate_indices = [total_idx + offset, total_idx, total_idx + 1]
        value_millions = None
        for idx in candidate_indices:
            if 0 <= idx < len(cells) and idx != date_idx:
                value_millions = _parse_flow_value(cells[idx])
                if value_millions is not None:
                    break

        if value_millions is None:
            logger.warning(
                "Farside: latest dated row (%s) has no parseable Total value.",
                label,
            )
            return None
        net_flow_usd = value_millions * 1_000_000.0
        logger.info(
            "Farside: latest ETF day %s, total net flow %.1fM USD.",
            label,
            value_millions,
        )
        return net_flow_usd

    logger.error("Farside: no dated data rows found in the table.")
    return None


def get_etf_net_flow() -> float | None:
    """Return latest day's total US spot BTC ETF net flow (USD) or None.

    Never raises; any failure is logged and reported as ``None``.
    """
    try:
        return _fetch_from_farside()
    except Exception as exc:  # noqa: BLE001 - provider must never crash the bot
        logger.error("ETF flow fetch failed: %s", exc)
        return None
