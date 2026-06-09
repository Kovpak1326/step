"""
Corporate / fund Bitcoin-holdings provider (swappable).

Tracks large BTC holders (e.g. MicroStrategy / Strategy) so the bot can alert
when a fund buys or sells. Isolated behind a single function so the data source
can be swapped later (e.g. an official API) without touching the bot logic.

Public contract
---------------
``get_company_btc_holdings(slug) -> float | None``
    Returns a company's current total BTC holdings, or ``None`` on failure.

``get_holdings(companies) -> dict[str, float]``
    Maps display name -> holdings for every company that resolved; companies
    that fail are simply omitted. Never raises.

Default source: bitcointreasuries.net public-company pages. If the page layout
changes, the error is logged and the entry is skipped; the bot keeps running.
"""

from __future__ import annotations

import logging
import re

import requests

import config

logger = logging.getLogger("btcbot.treasuries")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

# Patterns tried in order against the page HTML to extract the BTC holdings.
_HOLDINGS_PATTERNS = [
    re.compile(r"reported to hold\s+([\d,]+(?:\.\d+)?)\s*BTC", re.IGNORECASE),
    re.compile(r"hold\s+([\d,]+(?:\.\d+)?)\s*BTC", re.IGNORECASE),
    re.compile(r"\u20bf\s?([\d,]+(?:\.\d+)?)"),  # ₿845,256
]


def _parse_holdings(html: str) -> float | None:
    for pattern in _HOLDINGS_PATTERNS:
        match = pattern.search(html)
        if match:
            try:
                return float(match.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def get_company_btc_holdings(slug: str) -> float | None:
    """Return total BTC held by the company identified by ``slug`` or None."""
    url = config.BITCOINTREASURIES_BASE + slug
    try:
        resp = requests.get(
            url, headers=_HEADERS, timeout=config.HTTP_TIMEOUT_SECONDS
        )
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - provider must never crash the bot
        logger.error("Treasuries fetch failed for '%s': %s", slug, exc)
        return None

    holdings = _parse_holdings(resp.text)
    if holdings is None:
        logger.error("Treasuries: could not parse holdings for '%s'.", slug)
        return None
    logger.info("Treasuries: %s holds %.0f BTC.", slug, holdings)
    return holdings


def get_holdings(companies=None) -> dict[str, float]:
    """Return {display_name: btc_holdings} for the configured companies."""
    companies = companies or config.TREASURY_COMPANIES
    result: dict[str, float] = {}
    for name, slug in companies:
        value = get_company_btc_holdings(slug)
        if value is not None:
            result[name] = value
    return result
