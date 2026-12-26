"""Venue-specific perpetual trade candles for the daily backtest engine."""

import math
import os
import re
from datetime import date, datetime, timedelta, timezone

import httpx

_DAYS = {"1mo": 30, "3mo": 90, "6mo": 180, "1y": 365, "2y": 730}
_FIELDS = ("open", "high", "low", "close", "volume")


def _candle(row: dict, expected: date) -> dict:
    """Require every completed UTC session, including weekends, exactly once."""
    if row["trade_date"] != expected.isoformat() or row.get("provisional"):
        raise ValueError
    values = [row[field] for field in _FIELDS]
    if any(isinstance(value, bool) for value in values):
        raise ValueError
    prices = list(map(float, values))
    op, high, low, close, volume = prices
    if not all(map(math.isfinite, prices)) or volume < 0:
        raise ValueError
    if not 0 < low <= min(op, close) <= max(op, close) <= high:
        raise ValueError
    return {"date": row["trade_date"], **dict(zip(_FIELDS, prices))}


def fetch_perpetual_daily(symbol: str, period: str, interval: str) -> list[dict]:
    """Load a complete historical window from the SoSoValue v3 listing endpoint.

    A single request covers the longest supported window (730 of 2,000 rows).
    Never retry through the Yahoo proxy or expose upstream text in tool errors.
    """
    if interval != "1d":
        raise ValueError("SoSoValue perpetual backtests require interval='1d'.")
    if not re.fullmatch(r"[A-Z0-9]+-[A-Z0-9]+-PERP\.[A-Z0-9]+", symbol):
        raise ValueError("Expected a listing such as BTC-USDT-PERP.BINANCE.")
    key = os.getenv("SOSO_API_KEY", "").strip()
    if not key or not key.isascii() or not key.isprintable():
        raise ValueError("Configure SOSO_API_KEY in the local server environment.")

    today = datetime.now(timezone.utc).date()
    days = _DAYS[period]
    start = today - timedelta(days=days)
    try:
        response = httpx.get(
            f"https://openapi.sosovalue.com/openapi/v3/listings/{symbol}/candles",
            headers={"x-soso-api-key": key},
            params={
                "interval": "1d",
                "price_type": "trade",
                "from": start.isoformat(),
                "to": (today - timedelta(days=1)).isoformat(),
                "order": "asc",
                "limit": 2000,
            },
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        )
    except httpx.HTTPError:
        raise RuntimeError("Could not reach SoSoValue.") from None
    if response.status_code != 200:
        raise RuntimeError(f"SoSoValue returned HTTP {response.status_code}.")

    try:
        payload = response.json()
        if str(payload["code"]) != "0" or payload.get("warnings"):
            raise ValueError
        page = payload.get("pagination") or {}
        rows = payload["data"]["candles"]
        if page.get("has_more") or page.get("next_cursor") or len(rows) != days:
            raise ValueError
        return [_candle(row, start + timedelta(days=i)) for i, row in enumerate(rows)]
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise RuntimeError(
            "SoSoValue could not supply a complete, finalized daily series. "
            "Check listing, plan coverage and publication time."
        ) from None
