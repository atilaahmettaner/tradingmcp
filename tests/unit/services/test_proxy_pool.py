"""Webshare proxy-list mode of proxy_manager (no network: _download is stubbed)."""
import threading
import time

import pytest

from tradingmcp.core.services import proxy_manager as pm


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in ("WEBSHARE_API_KEY", "PROXY_ENABLED", "PROXY_USERNAME_PREFIX",
                "PROXY_PASSWORD", "PROXY_LIST_REFRESH_SECONDS", "PROXY_MODE"):
        monkeypatch.delenv(var, raising=False)
    pm._POOL.reset()
    yield
    pm._POOL.reset()


def _stub(monkeypatch, lists):
    """Make _download return successive lists (or raise if an item is an Exception)."""
    calls = []

    def fake(api_key):
        calls.append(api_key)
        item = lists[min(len(calls), len(lists)) - 1]
        if isinstance(item, Exception):
            raise item
        return list(item)

    monkeypatch.setattr(pm._ProxyPool, "_download", staticmethod(fake))
    return calls


def test_not_configured_without_key_or_credentials():
    assert pm.is_proxy_configured() is False
    assert pm.get_proxy_url() is None


def test_list_mode_returns_proxy_from_list(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    calls = _stub(monkeypatch, [["http://u:p@1.1.1.1:1", "http://u:p@2.2.2.2:2"]])
    assert pm.is_proxy_configured() is True
    for _ in range(20):
        assert pm.get_proxy_url() in {"http://u:p@1.1.1.1:1", "http://u:p@2.2.2.2:2"}
    assert calls == ["k"]  # fetched once, then served from cache


def test_list_mode_takes_precedence_over_residential(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    monkeypatch.setenv("PROXY_USERNAME_PREFIX", "res")
    monkeypatch.setenv("PROXY_PASSWORD", "x")
    _stub(monkeypatch, [["http://u:p@1.1.1.1:1"]])
    assert pm.get_proxy_url() == "http://u:p@1.1.1.1:1"


def test_disabled_flag_wins(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    monkeypatch.setenv("PROXY_ENABLED", "false")
    calls = _stub(monkeypatch, [["http://u:p@1.1.1.1:1"]])
    assert pm.get_proxy_url() is None
    assert calls == []


def test_first_fetch_failure_means_direct_connection(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    _stub(monkeypatch, [RuntimeError("api down")])
    assert pm.get_proxy_url() is None
    opener = pm.build_opener_with_proxy("ua")
    assert not any(isinstance(h, pm.urllib.request.ProxyHandler) and h.proxies
                   for h in opener.handlers)


def test_failed_fetch_is_not_retried_immediately(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    calls = _stub(monkeypatch, [RuntimeError("api down"), ["http://u:p@1.1.1.1:1"]])
    assert pm.get_proxy_url() is None
    assert pm.get_proxy_url() is None
    assert len(calls) == 1
    # Pretend the retry window has passed.
    pm._POOL._attempted_at -= pm._LIST_RETRY_SECONDS + 1
    assert pm.get_proxy_url() == "http://u:p@1.1.1.1:1"


def test_stale_list_refreshes_in_background_and_keeps_serving(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    release = threading.Event()
    calls = []

    def fake(api_key):
        calls.append(api_key)
        if len(calls) == 1:
            return ["http://u:p@1.1.1.1:1"]
        release.wait(5)
        return ["http://u:p@9.9.9.9:9"]

    monkeypatch.setattr(pm._ProxyPool, "_download", staticmethod(fake))
    assert pm.get_proxy_url() == "http://u:p@1.1.1.1:1"
    # Age the list past the TTL: the next call must not block on the API.
    pm._POOL._fetched_at -= 10_000
    pm._POOL._attempted_at -= 10_000
    t0 = time.monotonic()
    assert pm.get_proxy_url() == "http://u:p@1.1.1.1:1"
    assert time.monotonic() - t0 < 1
    release.set()
    for _ in range(50):
        if pm._POOL.get("k", 10_000) == "http://u:p@9.9.9.9:9":
            break
        time.sleep(0.05)
    assert pm.get_proxy_url() == "http://u:p@9.9.9.9:9"
    assert len(calls) == 2


def test_refresh_failure_keeps_old_list(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    _stub(monkeypatch, [["http://u:p@1.1.1.1:1"], RuntimeError("api down")])
    assert pm.get_proxy_url() == "http://u:p@1.1.1.1:1"
    pm._POOL._fetched_at -= 10_000
    pm._POOL._attempted_at -= 10_000
    pm._POOL._refresh("k")  # run the would-be background refresh inline
    assert pm.get_proxy_url() == "http://u:p@1.1.1.1:1"


def test_download_parses_and_filters(monkeypatch):
    pages = {
        pm._WEBSHARE_LIST_URL: {
            "next": "https://proxy.webshare.io/page2",
            "results": [
                {"username": "us er", "password": "p@ss", "proxy_address": "1.1.1.1",
                 "port": 6000, "valid": True},
                {"username": "u", "password": "p", "proxy_address": "2.2.2.2",
                 "port": 6001, "valid": False},
            ],
        },
        "https://proxy.webshare.io/page2": {
            "next": None,
            "results": [{"username": "u", "password": "p",
                         "proxy_address": "3.3.3.3", "port": 6002, "valid": True}],
        },
    }
    seen_auth = []

    class _Resp:
        def __init__(self, body): self.body = body
        def read(self): return pm.json.dumps(self.body).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _Opener:
        def open(self, req, timeout=None):
            seen_auth.append(req.get_header("Authorization"))
            return _Resp(pages[req.full_url])

    monkeypatch.setattr(pm.urllib.request, "build_opener", lambda *a: _Opener())
    urls = pm._ProxyPool._download("secret")
    assert urls == ["http://us%20er:p%40ss@1.1.1.1:6000", "http://u:p@3.3.3.3:6002"]
    assert seen_auth == ["Token secret", "Token secret"]


def test_opener_uses_list_proxy_with_embedded_credentials(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    _stub(monkeypatch, [["http://u:p@1.1.1.1:1"]])
    opener = pm.build_opener_with_proxy("ua")
    handlers = [h for h in opener.handlers
                if isinstance(h, pm.urllib.request.ProxyHandler) and h.proxies]
    assert handlers and handlers[0].proxies["https"] == "http://u:p@1.1.1.1:1"
    assert ("User-Agent", "ua") in opener.addheaders
