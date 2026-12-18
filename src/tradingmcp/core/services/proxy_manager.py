"""
Proxy Manager Service for tradingmcp.

Reads Webshare proxy credentials from ENVIRONMENT VARIABLES only.
Never hardcode credentials in this file.

Setup:
    export PROXY_HOST=p.webshare.io
    export PROXY_PORT=80
    export PROXY_USERNAME_PREFIX=hvfvdamo   # your username prefix
    export PROXY_PASSWORD=your_password_here

Or create a .env file (see .env.example) — never commit .env to git.

Proxy-list mode (Webshare free / datacenter plans):
    export WEBSHARE_API_KEY=your_api_key   # proxy.webshare.io → API keys

    When WEBSHARE_API_KEY is set it takes precedence over the rotating
    residential settings above. The proxy list (address, port, username,
    password) is downloaded from the Webshare API and refreshed every
    PROXY_LIST_REFRESH_SECONDS (default 1800). Free-plan proxies are replaced
    by Webshare over time, so the list is never hardcoded. Each request uses a
    random proxy that Webshare currently marks as valid.

Proxy mode (PROXY_MODE):
    always   (default) every proxied request goes through the proxy.
    fallback requests go direct first; a 429 (rate limited) response is
             retried once through the proxy. Saves proxy bandwidth (free
             plans have a monthly cap) while keeping rate limits covered.
    In both modes a 429 is retried once through a (fresh, random) proxy.

Usage:
    from tradingmcp.core.services.proxy_manager import get_proxy, build_opener_with_proxy

    proxies = get_proxy()                    # for requests library
    opener  = build_opener_with_proxy()      # for urllib
"""
from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from typing import Optional

import httpx

# Try loading .env file if python-dotenv is available
try:
    from dotenv import load_dotenv
    _env_path = os.path.join(os.path.dirname(__file__), "../../../../.env")
    load_dotenv(dotenv_path=_env_path, override=False)
except ImportError:
    pass


# ─── Read config from env ─────────────────────────────────────────────────────

def _env_int(name: str, default: int) -> int:
    """Read an int env var; a malformed value falls back with a stderr note
    instead of raising ValueError out of every proxied request."""
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        import sys
        print(f"[tradingmcp] ignoring non-numeric {name}={raw!r}, "
              f"using {default}", file=sys.stderr)
        return default


def _cfg() -> dict:
    return {
        "host":    os.environ.get("PROXY_HOST", "p.webshare.io"),
        "port":    os.environ.get("PROXY_PORT", "80"),
        "prefix":  os.environ.get("PROXY_USERNAME_PREFIX", ""),
        "password": os.environ.get("PROXY_PASSWORD", ""),
        "enabled": os.environ.get("PROXY_ENABLED", "true").lower() == "true",
        "min":     _env_int("PROXY_SESSION_MIN", 1),
        "max":     _env_int("PROXY_SESSION_MAX", 250),
        "api_key": os.environ.get("WEBSHARE_API_KEY", "").strip(),
        "list_ttl": max(60, _env_int("PROXY_LIST_REFRESH_SECONDS", 1800)),
    }


# ─── Webshare proxy-list mode ─────────────────────────────────────────────────

_WEBSHARE_LIST_URL = (
    "https://proxy.webshare.io/api/v2/proxy/list/?mode=direct&page=1&page_size=100"
)
_LIST_FETCH_TIMEOUT = 10
# After a failed list download, wait this long before trying again so an API
# outage does not turn every proxied request into another API call.
_LIST_RETRY_SECONDS = 60


class _ProxyPool:
    """Thread-safe cache of the Webshare proxy list.

    The first call downloads the list synchronously; later refreshes run in a
    background thread so a request never waits on the Webshare API while a
    (possibly stale) list is available. If a refresh fails the old list keeps
    serving until the next attempt.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._urls: list[str] = []
        self._meta: dict[str, dict] = {}   # url -> {"country", "city"}
        self._fetched_at = 0.0      # last successful download (monotonic)
        self._attempted_at = 0.0    # last attempt, successful or not
        self._refreshing = False

    def reset(self) -> None:
        with self._lock:
            self._urls = []
            self._meta = {}
            self._fetched_at = self._attempted_at = 0.0
            self._refreshing = False

    @staticmethod
    def _download(api_key: str) -> list[dict]:
        """Valid proxies as ``{"url", "country", "city"}`` dicts."""
        entries: list[dict] = []
        next_url: Optional[str] = _WEBSHARE_LIST_URL
        while next_url:
            req = urllib.request.Request(
                next_url,
                headers={"Authorization": f"Token {api_key}",
                         "User-Agent": "tradingmcp/1.0.0"},
            )
            # Plain opener: the list must never be fetched through a proxy.
            with urllib.request.build_opener().open(req, timeout=_LIST_FETCH_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for p in data.get("results", []):
                if not p.get("valid", True):
                    continue
                addr, port = p.get("proxy_address"), p.get("port")
                if not addr or not port:
                    continue
                user = urllib.parse.quote(str(p.get("username", "")), safe="")
                pwd = urllib.parse.quote(str(p.get("password", "")), safe="")
                entries.append({
                    "url": f"http://{user}:{pwd}@{addr}:{port}",
                    "country": p.get("country_code"),
                    "city": p.get("city_name"),
                })
            next_url = data.get("next")
        return entries

    def _refresh(self, api_key: str) -> None:
        try:
            entries = self._download(api_key)
            with self._lock:
                if entries:
                    self._urls = [e["url"] for e in entries]
                    self._meta = {e["url"]: {"country": e.get("country"),
                                             "city": e.get("city")}
                                  for e in entries}
                    self._fetched_at = time.monotonic()
            print(f"[tradingmcp] webshare: loaded {len(entries)} valid proxies",
                  file=sys.stderr, flush=True)
        except Exception as e:  # keep serving the old list
            print(f"[tradingmcp] webshare: proxy list refresh failed: "
                  f"{type(e).__name__}", file=sys.stderr, flush=True)
        finally:
            with self._lock:
                self._refreshing = False

    def get(self, api_key: str, ttl: int) -> Optional[str]:
        now = time.monotonic()
        with self._lock:
            have_list = bool(self._urls)
            stale = (now - self._fetched_at) >= ttl
            may_try = (now - self._attempted_at) >= _LIST_RETRY_SECONDS or not self._attempted_at
            start = stale and may_try and not self._refreshing
            if start:
                self._refreshing = True
                self._attempted_at = now
        if start:
            if have_list:
                threading.Thread(target=self._refresh, args=(api_key,),
                                 name="webshare-refresh", daemon=True).start()
            else:
                self._refresh(api_key)
        with self._lock:
            return random.choice(self._urls) if self._urls else None

    def describe(self, url: str) -> dict:
        """Webshare's location data for a proxy from the list ({} if unknown)."""
        with self._lock:
            return dict(self._meta.get(url, {}))

    def size(self) -> int:
        with self._lock:
            return len(self._urls)


_POOL = _ProxyPool()


_RATE_LIMITED = 429
_PROXY_MODES = ("always", "fallback")


def proxy_mode() -> str:
    """``always`` (default) or ``fallback`` — see the module docstring."""
    raw = os.environ.get("PROXY_MODE", "").strip().lower()
    if not raw:
        return "always"
    if raw not in _PROXY_MODES:
        print(f"[tradingmcp] ignoring unknown PROXY_MODE={raw!r}, using 'always'",
              file=sys.stderr)
        return "always"
    return raw


def _list_mode(c: dict) -> bool:
    return c["enabled"] and bool(c["api_key"])


def is_proxy_configured() -> bool:
    """Returns True only if all required env vars are set."""
    c = _cfg()
    if _list_mode(c):
        return True
    return c["enabled"] and bool(c["prefix"]) and bool(c["password"])


def get_proxy_url() -> Optional[str]:
    """Return a proxy URL for one request, or None if no proxy is available.

    List mode: a random valid proxy from the Webshare list (None while the
    list is empty, e.g. the API was unreachable on the first try — callers then
    connect directly). Residential mode: the rotating gateway with a random
    sticky session.
    """
    if not is_proxy_configured():
        return None
    c = _cfg()
    if _list_mode(c):
        return _POOL.get(c["api_key"], c["list_ttl"])
    session_id = random.randint(c["min"], c["max"])
    # URL-encode credentials: a password containing @ : / or # would
    # otherwise produce a proxy URL that parses to the wrong host/auth.
    user = urllib.parse.quote(f"{c['prefix']}-{session_id}", safe="")
    pwd = urllib.parse.quote(c["password"], safe="")
    return f"http://{user}:{pwd}@{c['host']}:{c['port']}"


def _primary_proxy_url() -> Optional[str]:
    """Proxy for a request's FIRST attempt: none in fallback mode."""
    if proxy_mode() == "fallback":
        return None
    return get_proxy_url()


def get_proxy() -> Optional[dict]:
    """Return proxy dict for the `requests` library. Returns None if not configured."""
    url = get_proxy_url()
    if not url:
        return None
    return {"http": url, "https": url}


def get_httpx_proxy() -> Optional[str]:
    """Return a single proxy URL string for ``httpx.AsyncClient(proxy=...)``.

    Returns None if not configured, and in fallback mode (the first attempt
    goes direct; see :func:`aget_with_rate_limit_fallback`). httpx (0.27+)
    accepts a single ``proxy`` arg that applies to both http and https, which
    matches how this repo has always treated the Webshare proxy.
    """
    return _primary_proxy_url()


def _opener(proxy_url: Optional[str], user_agent: str) -> urllib.request.OpenerDirector:
    if proxy_url:
        # urllib's ProxyHandler sends Proxy-Authorization from the credentials
        # embedded in the proxy URL (it unquotes them), so no separate auth
        # handler is needed — and list-mode proxies each have their own host.
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        opener = urllib.request.build_opener(handler)
    else:
        opener = urllib.request.build_opener()
    opener.addheaders = [("User-Agent", user_agent)]
    return opener


def build_opener_with_proxy(
    user_agent: str = "tradingmcp/1.0.0",
) -> urllib.request.OpenerDirector:
    """
    Build a urllib OpenerDirector for a request's first attempt: with a proxy
    if configured (and PROXY_MODE is not ``fallback``), plain otherwise.
    Services degrade gracefully when no proxy is set — no crashes.
    """
    return _opener(_primary_proxy_url(), user_agent)


def build_proxy_opener(
    user_agent: str = "tradingmcp/1.0.0",
) -> Optional[urllib.request.OpenerDirector]:
    """An opener that always goes through a proxy, or None if none is available.

    For callers that already tried a direct connection and now fall back.
    """
    proxy_url = get_proxy_url()
    return _opener(proxy_url, user_agent) if proxy_url else None


def open_with_rate_limit_fallback(
    req: urllib.request.Request,
    timeout: float,
    user_agent: str = "tradingmcp/1.0.0",
):
    """``opener.open(req)`` that retries a 429 once through a proxy.

    The first attempt follows PROXY_MODE (direct in fallback mode). Any other
    error, or a 429 with no proxy available, is raised unchanged.
    """
    try:
        return build_opener_with_proxy(user_agent).open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code != _RATE_LIMITED:
            raise
        retry = build_proxy_opener(user_agent)
        if retry is None:
            raise
        e.close()
        return retry.open(req, timeout=timeout)


async def aget_with_rate_limit_fallback(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout: float = 12,
) -> httpx.Response:
    """``client.get(url)`` that retries a 429 once through a proxy.

    ``client`` is the caller's client for the first attempt (built with
    :func:`get_httpx_proxy`). The retry uses a short-lived client on a proxy
    with the same headers and timeout. Without a proxy the 429 is returned.
    """
    resp = await client.get(url)
    if getattr(resp, "status_code", None) != _RATE_LIMITED:
        return resp
    import asyncio
    # The first list download is blocking; keep it off the event loop.
    proxy_url = await asyncio.to_thread(get_proxy_url)
    if not proxy_url:
        return resp
    async with httpx.AsyncClient(timeout=timeout, headers=headers, proxy=proxy_url) as pc:
        return await pc.get(url)


_IP_ECHO_URL = "https://api.ipify.org?format=json"
_GEO_URL = "https://ipinfo.io/{ip}/json"


def check_proxy() -> dict:
    """Test proxy connectivity. Returns the exit IP and, when known, country/city.

    The exit IP comes from ipify through the proxy. Location comes from the
    Webshare list in proxy-list mode; otherwise ipinfo.io is asked about that
    IP directly (best effort). ipinfo is not called THROUGH the proxy: it
    rate-limits shared datacenter proxy IPs (HTTP 429), which used to make the
    whole check report a working proxy as broken.
    """
    status: dict = {
        "configured": is_proxy_configured(),
        "ok": False,
        "ip": None, "country": None, "city": None, "error": None,
    }

    if not is_proxy_configured():
        status["error"] = (
            "Proxy not configured. Set WEBSHARE_API_KEY (proxy-list mode) or "
            "PROXY_HOST, PROXY_USERNAME_PREFIX, PROXY_PASSWORD in your "
            "environment or .env file."
        )
        return status

    try:
        proxy_url = get_proxy_url()
        if not proxy_url:
            raise RuntimeError("no proxy available (Webshare proxy list is empty)")
        with _opener(proxy_url, "tradingmcp/1.0.0").open(_IP_ECHO_URL, timeout=12) as resp:
            status["ip"] = json.loads(resp.read()).get("ip")
        status["ok"] = bool(status["ip"])
    except Exception as e:
        status["error"] = str(e)
        return status

    geo = _POOL.describe(proxy_url)
    if not geo.get("country"):
        try:
            with _opener(None, "tradingmcp/1.0.0").open(
                _GEO_URL.format(ip=status["ip"]), timeout=8
            ) as resp:
                data = json.loads(resp.read())
            geo = {"country": data.get("country"), "city": data.get("city")}
        except Exception:
            geo = {}  # location is optional; the proxy itself works
    status.update(country=geo.get("country"), city=geo.get("city"))
    return status
