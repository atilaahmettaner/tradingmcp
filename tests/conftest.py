import pytest

from tradingmcp.core.services import proxy_manager
from tradingmcp.core.utils import http_cache

# proxy_manager loads a local .env via python-dotenv on import; a developer's
# real proxy settings must not turn unit tests into network calls.
_PROXY_ENV = (
    "WEBSHARE_API_KEY", "PROXY_ENABLED", "PROXY_MODE", "PROXY_HOST", "PROXY_PORT",
    "PROXY_USERNAME_PREFIX", "PROXY_PASSWORD", "PROXY_LIST_REFRESH_SECONDS",
)


@pytest.fixture(autouse=True)
def _isolated_network_state(monkeypatch):
    """Tests fake upstream responses per test: start every test with no proxy
    configuration and an empty response cache, so nothing leaks between tests."""
    for var in _PROXY_ENV:
        monkeypatch.delenv(var, raising=False)
    proxy_manager._POOL.reset()
    http_cache.clear()
    yield
    http_cache.clear()
    proxy_manager._POOL.reset()
