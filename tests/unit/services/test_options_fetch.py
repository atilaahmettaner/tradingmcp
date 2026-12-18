"""options_service._fetch: sessions per route, 429 → proxy, 401 re-handshake, cache."""
import io
import json
import urllib.error

import pytest

from tradingmcp.core.services import options_service as os_
from tradingmcp.core.services import proxy_manager as pm

URL = "https://query2.finance.yahoo.com/v7/finance/options/AAPL"


@pytest.fixture(autouse=True)
def _no_sessions():
    os_._SESSIONS.clear()
    yield
    os_._SESSIONS.clear()


class _Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _http_error(url, code):
    return urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b""))


class _Yahoo:
    """Fake Yahoo: plays a script of status codes per (route, step)."""

    def __init__(self, data_codes=None, crumb_codes=None):
        self.data_codes = data_codes or {}     # route -> [codes for data calls]
        self.crumb_codes = crumb_codes or {}   # route -> [codes for getcrumb]
        self.log = []                          # (route, kind)
        self.proxies_used = []

    def opener_factory(self, proxy_url=None):
        route = "proxy" if proxy_url else "direct"
        if proxy_url:
            self.proxies_used.append(proxy_url)
        yahoo = self

        class _O:
            def open(self, req, timeout=None):
                url = getattr(req, "full_url", req)
                if "fc.yahoo.com" in url:
                    return _Resp(b"")
                if "getcrumb" in url:
                    yahoo.log.append((route, "crumb"))
                    codes = yahoo.crumb_codes.get(route, [])
                    code = codes.pop(0) if codes else 200
                    if code != 200:
                        raise _http_error(url, code)
                    return _Resp(f"crumb-{route}".encode())
                yahoo.log.append((route, "data"))
                assert f"crumb=crumb-{route}" in url
                codes = yahoo.data_codes.get(route, [])
                code = codes.pop(0) if codes else 200
                if code != 200:
                    raise _http_error(url, code)
                return _Resp(json.dumps({"route": route}).encode())
        return _O()


@pytest.fixture
def yahoo(monkeypatch):
    def install(**kw):
        y = _Yahoo(**kw)
        monkeypatch.setattr(os_, "_new_session_opener", y.opener_factory)
        return y
    return install


@pytest.fixture
def proxy_list(monkeypatch):
    urls = iter(f"http://u:p@10.0.0.{i}:1" for i in range(1, 50))
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    monkeypatch.setattr(pm, "get_proxy_url", lambda: next(urls))


def test_no_proxy_goes_direct_and_caches(yahoo):
    y = yahoo()
    assert os_._fetch(URL) == {"route": "direct"}
    assert os_._fetch(URL) == {"route": "direct"}
    assert y.log == [("direct", "crumb"), ("direct", "data")]


def test_always_mode_uses_one_sticky_proxy(yahoo, proxy_list):
    y = yahoo()
    os_._fetch(URL)
    os_._fetch(URL + "?date=1")
    assert y.log == [("proxy", "crumb"), ("proxy", "data"), ("proxy", "data")]
    assert y.proxies_used == ["http://u:p@10.0.0.1:1"]


def test_fallback_mode_429_retries_on_proxy(yahoo, proxy_list, monkeypatch):
    monkeypatch.setenv("PROXY_MODE", "fallback")
    y = yahoo(data_codes={"direct": [429]})
    assert os_._fetch(URL) == {"route": "proxy"}
    assert y.log == [("direct", "crumb"), ("direct", "data"),
                     ("proxy", "crumb"), ("proxy", "data")]


def test_fallback_mode_429_on_crumb_handshake(yahoo, proxy_list, monkeypatch):
    monkeypatch.setenv("PROXY_MODE", "fallback")
    yahoo(crumb_codes={"direct": [429]})
    assert os_._fetch(URL) == {"route": "proxy"}


def test_always_mode_429_switches_to_a_new_proxy(yahoo, proxy_list):
    y = yahoo(data_codes={"proxy": [429]})
    assert os_._fetch(URL) == {"route": "proxy"}
    assert y.proxies_used == ["http://u:p@10.0.0.1:1", "http://u:p@10.0.0.2:1"]


def test_429_without_proxy_is_raised(yahoo):
    yahoo(data_codes={"direct": [429]})
    with pytest.raises(urllib.error.HTTPError) as ei:
        os_._fetch(URL)
    assert ei.value.code == 429


def test_401_rehandshakes_same_route(yahoo):
    y = yahoo(data_codes={"direct": [401]})
    assert os_._fetch(URL) == {"route": "direct"}
    assert y.log == [("direct", "crumb"), ("direct", "data"),
                     ("direct", "crumb"), ("direct", "data")]


def test_other_errors_are_not_retried_or_cached(yahoo):
    yahoo(data_codes={"direct": [500]})
    with pytest.raises(urllib.error.HTTPError):
        os_._fetch(URL)
    assert os_._fetch(URL) == {"route": "direct"}  # not served from cache
