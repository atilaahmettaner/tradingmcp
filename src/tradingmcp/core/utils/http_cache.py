"""Short-lived in-process cache for upstream (Yahoo) JSON responses.

Why: the same symbol is often fetched several times within seconds — a quote
followed by a snapshot, compare_strategies + walk_forward on the same history,
an options chain and its unusual-activity scan. Each repeat costs latency,
upstream rate limit and (through a proxy) metered bandwidth.

Values are stored as serialized JSON bytes and parsed on every hit, so a
caller that mutates what it gets back can never corrupt the cache. Only
successful responses are stored; errors are never cached.

TTLs (seconds; 0 disables that cache):
    YAHOO_QUOTE_CACHE_SECONDS    quotes / extended hours   (default 30)
    YAHOO_HISTORY_CACHE_SECONDS  OHLCV history (backtests)  (default 300)
    YAHOO_OPTIONS_CACHE_SECONDS  options chains             (default 60)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections import OrderedDict
from typing import Any, Optional


def _max_entries() -> int:
    """Entry cap, YAHOO_CACHE_MAX_ENTRIES (default 2048, minimum 16).

    A year of daily candles is ~15 KB, so 2048 entries stay around 30 MB.
    The cap must exceed the largest batch scanned in one go: with fewer
    entries than symbols, an in-order scan evicts each entry just before the
    next scan needs it and never hits.
    """
    try:
        return max(16, int(os.environ.get("YAHOO_CACHE_MAX_ENTRIES", "2048")))
    except ValueError:
        return 2048


_MAX_ENTRIES = _max_entries()

_DEFAULTS = {
    "quote": ("YAHOO_QUOTE_CACHE_SECONDS", 30),
    "history": ("YAHOO_HISTORY_CACHE_SECONDS", 300),
    "options": ("YAHOO_OPTIONS_CACHE_SECONDS", 60),
}


def ttl(kind: str) -> int:
    """TTL in seconds for a cache kind ('quote', 'history', 'options')."""
    name, default = _DEFAULTS[kind]
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        print(f"[tradingmcp] ignoring non-numeric {name}={raw!r}, using {default}",
              file=sys.stderr)
        return default


class _TTLCache:
    def __init__(self, max_entries: int = _MAX_ENTRIES) -> None:
        self._lock = threading.Lock()
        self._data: "OrderedDict[str, tuple[float, bytes]]" = OrderedDict()
        self._max = max_entries

    def get(self, key: str) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires, body = item
            if expires <= now:
                del self._data[key]
                return None
            self._data.move_to_end(key)
        return json.loads(body)

    def put(self, key: str, value: Any, seconds: int) -> None:
        if seconds <= 0:
            return
        body = json.dumps(value, separators=(",", ":")).encode("utf-8")
        with self._lock:
            self._data[key] = (time.monotonic() + seconds, body)
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


_CACHE = _TTLCache()


def get(kind: str, key: str) -> Optional[Any]:
    """Cached JSON for ``key`` (a URL), or None. Disabled kinds always miss."""
    if ttl(kind) <= 0:
        return None
    return _CACHE.get(f"{kind}:{key}")


def put(kind: str, key: str, value: Any) -> None:
    _CACHE.put(f"{kind}:{key}", value, ttl(kind))


def clear() -> None:
    _CACHE.clear()
