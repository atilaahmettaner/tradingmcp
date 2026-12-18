"""PROXY_MODE and the 429 → proxy retry helpers (no network)."""
import io
import urllib.error
import urllib.request

import pytest

from tradingmcp.core.services import proxy_manager as pm

PROXY = "http://u:p@1.1.1.1:1"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in ("WEBSHARE_API_KEY", "PROXY_ENABLED", "PROXY_USERNAME_PREFIX",
                "PROXY_PASSWORD", "PROXY_MODE"):
        monkeypatch.delenv(var, raising=False)
    pm._POOL.reset()
    yield
    pm._POOL.reset()


@pytest.fixture
def with_proxy(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    monkeypatch.setattr(pm._ProxyPool, "_download", staticmethod(lambda k: [{"url": PROXY}]))


def _proxy_of(opener):
    for h in opener.handlers:
        if isinstance(h, urllib.request.ProxyHandler) and h.proxies.get("https"):
            return h.proxies["https"]
    return None


def test_mode_default_and_invalid(monkeypatch):
    assert pm.proxy_mode() == "always"
    monkeypatch.setenv("PROXY_MODE", "Fallback")
    assert pm.proxy_mode() == "fallback"
    monkeypatch.setenv("PROXY_MODE", "sometimes")
    assert pm.proxy_mode() == "always"


def test_always_mode_first_attempt_uses_proxy(with_proxy):
    assert pm.get_httpx_proxy() == PROXY
    assert _proxy_of(pm.build_opener_with_proxy()) == PROXY


def test_fallback_mode_first_attempt_is_direct(with_proxy, monkeypatch):
    monkeypatch.setenv("PROXY_MODE", "fallback")
    assert pm.get_httpx_proxy() is None
    assert _proxy_of(pm.build_opener_with_proxy()) is None
    assert _proxy_of(pm.build_proxy_opener()) == PROXY


def test_build_proxy_opener_none_without_proxy():
    assert pm.build_proxy_opener() is None


# ── sync helper ──────────────────────────────────────────────────────────────

class _Opener:
    def __init__(self, label, log, fail_with=None):
        self.label, self.log, self.fail_with = label, log, fail_with

    def open(self, req, timeout=None):
        self.log.append(self.label)
        if self.fail_with:
            raise urllib.error.HTTPError(req.full_url, self.fail_with, "x", {}, io.BytesIO(b""))
        return io.BytesIO(b"ok")


def _patch_openers(monkeypatch, first_status, proxy_available=True):
    log = []
    monkeypatch.setattr(pm, "build_opener_with_proxy",
                        lambda ua="": _Opener("first", log, first_status))
    monkeypatch.setattr(pm, "build_proxy_opener",
                        lambda ua="": _Opener("proxy", log) if proxy_available else None)
    return log


def test_sync_429_retries_through_proxy(monkeypatch):
    log = _patch_openers(monkeypatch, 429)
    req = urllib.request.Request("https://example.test/q")
    assert pm.open_with_rate_limit_fallback(req, 5).read() == b"ok"
    assert log == ["first", "proxy"]


def test_sync_other_errors_are_not_retried(monkeypatch):
    log = _patch_openers(monkeypatch, 404)
    with pytest.raises(urllib.error.HTTPError) as ei:
        pm.open_with_rate_limit_fallback(urllib.request.Request("https://example.test/q"), 5)
    assert ei.value.code == 404 and log == ["first"]


def test_sync_429_without_proxy_is_raised(monkeypatch):
    log = _patch_openers(monkeypatch, 429, proxy_available=False)
    with pytest.raises(urllib.error.HTTPError) as ei:
        pm.open_with_rate_limit_fallback(urllib.request.Request("https://example.test/q"), 5)
    assert ei.value.code == 429 and log == ["first"]


def test_sync_success_makes_one_request(monkeypatch):
    log = _patch_openers(monkeypatch, None)
    pm.open_with_rate_limit_fallback(urllib.request.Request("https://example.test/q"), 5)
    assert log == ["first"]


# ── async helper ─────────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status):
        self.status_code = status


class _Client:
    def __init__(self, status, log, label):
        self.status, self.log, self.label = status, log, label

    async def get(self, url):
        self.log.append(self.label)
        return _Resp(self.status)


async def test_async_429_retries_through_proxy(with_proxy, monkeypatch):
    log, seen = [], {}

    class _ProxyClient(_Client):
        def __init__(self, timeout=None, headers=None, proxy=None):
            seen.update(timeout=timeout, headers=headers, proxy=proxy)
            super().__init__(200, log, "proxy")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(pm.httpx, "AsyncClient", _ProxyClient)
    resp = await pm.aget_with_rate_limit_fallback(
        _Client(429, log, "first"), "https://example.test/q",
        headers={"User-Agent": "ua"}, timeout=7,
    )
    assert resp.status_code == 200
    assert log == ["first", "proxy"]
    assert seen == {"timeout": 7, "headers": {"User-Agent": "ua"}, "proxy": PROXY}


async def test_async_429_without_proxy_returns_429():
    log = []
    resp = await pm.aget_with_rate_limit_fallback(_Client(429, log, "first"), "https://x.test")
    assert resp.status_code == 429 and log == ["first"]


async def test_async_success_makes_one_request(with_proxy):
    log = []
    resp = await pm.aget_with_rate_limit_fallback(_Client(200, log, "first"), "https://x.test")
    assert resp.status_code == 200 and log == ["first"]
