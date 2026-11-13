from pathlib import Path

import httpx
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def mock_handler(request: httpx.Request) -> httpx.Response:
    """Offline stand-in for every source in config.yaml."""
    host, url = request.url.host, str(request.url)
    if host == "api.nytimes.com":
        assert request.url.params.get("api-key") == "test-nyt"
        return httpx.Response(200, content=fixture("nyt_topstories_world.json"))
    if host == "api.stlouisfed.org":
        assert request.url.params.get("api_key") == "test-fred"
        return httpx.Response(200, content=fixture("fred_sp500.json"))
    if "bbci.co.uk" in url:
        return httpx.Response(200, content=fixture("rss_bbc_style.xml"))
    if "theguardian.com" in url:
        return httpx.Response(200, content=fixture("rss_guardian_style.xml"))
    return httpx.Response(503)  # NPR, CBC, SCMP: exercise the failure path


@pytest.fixture
def client():
    with httpx.Client(transport=httpx.MockTransport(mock_handler)) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_real_keys(monkeypatch):
    for k in ("NYT_API_KEY", "FRED_API_KEY", "ANTHROPIC_API_KEY", "MARKET_DATA_API_KEY"):
        monkeypatch.delenv(k, raising=False)
