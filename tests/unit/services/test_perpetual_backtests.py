"""Exercise the three backtest tools with local fixtures and no live API key."""

import math
from datetime import date, timedelta
from unittest.mock import patch

import httpx
import pytest

from tradingmcp import server
from tradingmcp.core.services import backtest_service as backtest
from tradingmcp.core.services import sosovalue_service as provider

SYMBOL = "sosovalue:BTC-USDT-PERP.BINANCE"
TODAY = date(2026, 1, 8)


def _payload(days: int = 30) -> dict:
    rows = []
    for i in range(days):
        price = 100 + 10 * math.sin(i / 5)
        rows.append(
            {
                "trade_date": (TODAY - timedelta(days=days - i)).isoformat(),
                "open": str(price),
                "high": str(price + 2),
                "low": str(price - 2),
                "close": str(price + 1),
                "volume": "17.25",
            }
        )
    return {"code": 0, "data": {"candles": rows}}


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setenv("SOSO_API_KEY", "test-secret")
    with patch.object(provider, "datetime") as clock, patch.object(httpx, "get") as get:
        clock.now.return_value.date.return_value = TODAY
        with patch.object(backtest, "_fetch_ohlcv") as yahoo:
            yield get
            yahoo.assert_not_called()


def test_venue_prices_drive_daily_tools(feed):
    feed.return_value = httpx.Response(200, json=_payload(365))
    result = server.backtest_strategy(SYMBOL, "rsi", period="1y")
    assert result["sharpe_periods_per_year"] == 365
    assert result["candles_analyzed"] == 365
    assert result["date_from"] == "2025-01-08"
    assert result["date_to"] == "2026-01-07"
    assert result["total_trades"] > 0
    url = feed.call_args.args[0]
    args = feed.call_args.kwargs
    assert (
        url
        == "https://openapi.sosovalue.com/openapi/v3/listings/BTC-USDT-PERP.BINANCE/candles"
    )
    assert args["params"] == {
        "interval": "1d",
        "price_type": "trade",
        "from": "2025-01-08",
        "to": "2026-01-07",
        "order": "asc",
        "limit": 2000,
    }
    assert args["headers"] == {"x-soso-api-key": "test-secret"}
    assert not args["follow_redirects"] and not args["trust_env"]
    comparison = server.compare_strategies(SYMBOL, period="1y")
    forward = server.walk_forward_backtest_strategy(SYMBOL, "rsi", period="1y")
    assert len(comparison["ranking"]) == 9
    assert len(forward["folds"]) == 3
    for output in (result, comparison, forward):
        assert "https://sosovalue.com/developer" in output["data_source"]
        assert "funding" in output["price_basis"]
        assert "test-secret" not in str(output)
    assert feed.call_count == 3
    explicit = backtest.run_backtest(SYMBOL, "rsi", periods_per_year=360)
    assert explicit["sharpe_periods_per_year"] == 360


def test_bad_inputs_do_not_request_data(feed, monkeypatch):
    for ticker in ("BTC-USD", "AAPL.US", "../BTC-USDT-PERP.BINANCE"):
        assert "error" in server.backtest_strategy("sosovalue:" + ticker, "rsi")
    assert "error" in server.backtest_strategy(SYMBOL, "rsi", interval="1h")
    monkeypatch.delenv("SOSO_API_KEY")
    assert "SOSO_API_KEY" in server.compare_strategies(SYMBOL)["error"]
    feed.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"provisional": True},
        {"trade_date": "2026-01-07"},
        {"close": "0"},
        {"volume": "nan"},
        {"low": True},
        {"high": "1"},
    ],
)
def test_bad_candle_rejects_window(feed, change):
    payload = _payload()
    payload["data"]["candles"][0].update(change)
    feed.return_value = httpx.Response(200, json=payload)
    assert "error" in server.backtest_strategy(SYMBOL, "rsi", period="1mo")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(302),
        httpx.Response(403, text="test-secret"),
        httpx.Response(200, json={"code": 1, "message": "test-secret"}),
        httpx.Response(200, json={**_payload(), "warnings": ["test-secret"]}),
        httpx.Response(200, json={**_payload(), "pagination": {"has_more": True}}),
        httpx.Response(200, json=_payload(29)),
        httpx.Response(200, text="test-secret"),
        httpx.ConnectError("test-secret"),
    ],
)
def test_errors_are_sanitized_and_never_retried(feed, response):
    feed.side_effect = [response]
    error = server.compare_strategies(SYMBOL, period="1mo")["error"]
    assert "SoSoValue" in error
    assert "test-secret" not in error
    feed.assert_called_once()


def test_unprefixed_symbols_still_use_yahoo():
    with patch.object(backtest, "_fetch_ohlcv", return_value=[]) as fetch:
        server.backtest_strategy("BTC-USD", "rsi")
    fetch.assert_called_once_with("BTC-USD", "1y", "1d")
