"""Short-lived Yahoo response cache (core/utils/http_cache.py)."""
import asyncio
import io
import json

import pytest

from tradingmcp.core.services import backtest_service as bt
from tradingmcp.core.services import yahoo_finance_service as yf
from tradingmcp.core.utils import http_cache


def test_put_get_roundtrip_returns_fresh_copies():
    http_cache.put("quote", "u", {"a": [1, 2]})
    first = http_cache.get("quote", "u")
    first["a"].append(3)  # caller mutates its copy
    assert http_cache.get("quote", "u") == {"a": [1, 2]}


def test_kinds_are_separate():
    http_cache.put("quote", "u", 1)
    assert http_cache.get("history", "u") is None


def test_expiry(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(http_cache.time, "monotonic", lambda: now[0])
    http_cache.put("quote", "u", 1)
    now[0] += 29
    assert http_cache.get("quote", "u") == 1
    now[0] += 2
    assert http_cache.get("quote", "u") is None


def test_zero_ttl_disables(monkeypatch):
    monkeypatch.setenv("YAHOO_QUOTE_CACHE_SECONDS", "0")
    http_cache.put("quote", "u", 1)
    assert http_cache.get("quote", "u") is None


def test_bad_ttl_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("YAHOO_HISTORY_CACHE_SECONDS", "abc")
    assert http_cache.ttl("history") == 300


def test_size_is_bounded(monkeypatch):
    monkeypatch.setattr(http_cache._CACHE, "_max", 3)
    for i in range(5):
        http_cache.put("quote", f"u{i}", i)
    assert len(http_cache._CACHE) == 3
    assert http_cache.get("quote", "u0") is None
    assert http_cache.get("quote", "u4") == 4


# ── integration with the Yahoo fetchers ──────────────────────────────────────

def _chart(close=10.0):
    return {"chart": {"result": [{
        "meta": {"regularMarketPrice": close, "currency": "USD", "symbol": "X",
                 "regularMarketTime": 1_700_000_000},
        "timestamp": [1_700_000_000 - 86_400, 1_700_000_000],
        "indicators": {"quote": [{"open": [9, 10], "high": [9, 10], "low": [9, 10],
                                  "close": [9.0, close], "volume": [1, 1]}]},
    }]}}


def test_sync_quote_is_cached(monkeypatch):
    calls = []

    class _Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout, ua):
        calls.append(req.full_url)
        return _Resp(json.dumps(_chart()).encode())

    monkeypatch.setattr(yf, "open_with_rate_limit_fallback", fake_open)
    a = yf.get_price("X")
    b = yf.get_price("X")
    assert "error" not in a and a["price"] == b["price"]
    assert len(calls) == 1


def test_errors_are_not_cached(monkeypatch):
    calls = []

    def failing(req, timeout, ua):
        calls.append(1)
        raise OSError("boom")

    monkeypatch.setattr(yf, "open_with_rate_limit_fallback", failing)
    assert "error" in yf.get_price("X")
    assert "error" in yf.get_price("X")
    assert len(calls) == 2


def test_async_and_sync_share_the_cache(monkeypatch):
    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    calls = []

    async def fake_aget(client, url, **k):
        calls.append(url)

        class _R:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return _chart(12.0)
        return _R()

    monkeypatch.setattr(yf.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(yf, "aget_with_rate_limit_fallback", fake_aget)
    monkeypatch.setattr(yf, "open_with_rate_limit_fallback",
                        lambda *a: pytest.fail("sync fetch should hit the cache"))
    first = asyncio.run(yf.get_price_async("X"))
    second = yf.get_price("X")
    assert first["price"] == second["price"] == 12.0
    assert len(calls) == 1


def test_history_is_cached(monkeypatch):
    calls = []

    class _Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=None):
        calls.append(1)
        return _Resp(json.dumps(_chart()).encode())

    monkeypatch.setattr(bt.urllib.request, "urlopen", fake_urlopen)
    c1 = bt._fetch_ohlcv("X", "1y")
    c1[0]["close"] = -1  # caller mutation must not reach the cache
    c2 = bt._fetch_ohlcv("X", "1y")
    assert len(calls) == 1 and c2[0]["close"] != -1


def test_entry_cap_from_env(monkeypatch):
    from tradingmcp.core.utils import http_cache
    monkeypatch.setenv("YAHOO_CACHE_MAX_ENTRIES", "4")
    assert http_cache._max_entries() == 16          # floor
    monkeypatch.setenv("YAHOO_CACHE_MAX_ENTRIES", "5000")
    assert http_cache._max_entries() == 5000
    monkeypatch.setenv("YAHOO_CACHE_MAX_ENTRIES", "x")
    assert http_cache._max_entries() == 2048
    monkeypatch.delenv("YAHOO_CACHE_MAX_ENTRIES")
    assert http_cache._max_entries() >= 600         # a BIST TUM scan fits
