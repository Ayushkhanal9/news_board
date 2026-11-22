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
    if host == "fred.stlouisfed.org":
        path = FIXTURES / f"fred_{request.url.params.get('id')}.csv"
        return httpx.Response(200, content=(path if path.exists() else FIXTURES / "fred_SP500.csv").read_bytes())
    if host == "www.bankofcanada.ca":
        return httpx.Response(200, content=fixture("boc_V39079.json"))
    if "bbci.co.uk" in url:
        return httpx.Response(200, content=fixture("rss_bbc_style.xml"))
    if "theguardian.com" in url:
        return httpx.Response(200, content=fixture("rss_guardian_style.xml"))
    if host == "www.alphavantage.co":
        return httpx.Response(200, content=fixture("alphavantage_NVDA.json"))
    if host == "hn.algolia.com":
        if request.url.path.endswith("search_by_date"):
            return httpx.Response(200, json={"hits": [
                {"objectID": "2", "title": "Ask HN: Who is hiring? (November 2026)", "created_at": "2026-11-02T16:00:00Z"},
                {"objectID": "9", "title": "Ask HN: Who wants to be hired? (November 2026)", "created_at": "2026-11-02T16:00:00Z"},
                {"objectID": "1", "title": "Ask HN: Who is hiring? (October 2026)", "created_at": "2026-10-01T16:00:00Z"}]})
        story = request.url.params.get("tags").split("story_")[1]
        ai = bool(request.url.params.get("query"))
        return httpx.Response(200, json={"nbHits": {("2", False): 400, ("2", True): 180, ("1", False): 400, ("1", True): 160}[(story, ai)]})
    return httpx.Response(503)  # NPR, CBC, SCMP, ET and the AI feeds: exercise the failure path


@pytest.fixture
def client():
    with httpx.Client(transport=httpx.MockTransport(mock_handler)) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_real_keys(monkeypatch):
    for k in ("NYT_API_KEY", "FRED_API_KEY", "ANTHROPIC_API_KEY", "MARKET_DATA_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    """Tests never launch the real `claude` CLI; CLI tests pass a fake runner."""
    monkeypatch.setattr("app.pipeline.flow.find_cli", lambda path="claude": None)


@pytest.fixture(autouse=True)
def _no_real_deepseek(monkeypatch):
    """Tests never read the shared DeepSeek key; DeepSeek tests pass a mock client."""
    monkeypatch.setattr("app.pipeline.flow.deepseek_key", lambda llm: None)
    monkeypatch.setattr("app.pipeline.flow.time.sleep", lambda s: None)  # retries don't wait in tests
    monkeypatch.setattr("app.pipeline.run.time.sleep", lambda s: None)


@pytest.fixture(autouse=True)
def _answers_file(tmp_path, monkeypatch):
    """Tests never read or write the real data/answers.json."""
    monkeypatch.setattr("app.pipeline.predictions.ANSWERS_FILE", tmp_path / "answers.json")
