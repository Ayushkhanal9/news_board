from datetime import date, datetime, timezone

import httpx
import pytest

from app.pipeline.gather import clean_text, clean_url
from app.pipeline.gather.markets import fetch_fred_closes, parse_fred_latest
from app.pipeline.gather.nyt_api import fetch_top_stories, parse_top_stories
from app.pipeline.gather.rss import fetch_feed, parse_feed
from tests.conftest import fixture


def test_clean_url_strips_tracking():
    assert clean_url("https://a.example/x?at_medium=RSS&at_campaign=rss") == "https://a.example/x"
    assert clean_url("https://a.example/x?utm_source=rss&CMP=feed&page=2#top") == "https://a.example/x?page=2"
    assert clean_url("https://a.example/x.html?smid=url-share") == "https://a.example/x.html"


def test_clean_text_strips_html_and_trims():
    assert clean_text("<p>A &amp; B</p><p>C</p>") == "A & B C"
    assert len(clean_text("word " * 500)) == 600


def test_rss_bbc_style():
    arts = parse_feed(fixture("rss_bbc_style.xml"), "bbc")
    assert [a.title for a in arts] == [
        "Central bank holds rates steady as inflation cools",
        "Chipmaker shares slide after export curbs widen",
    ]  # undated item dropped
    a = arts[0]
    assert a.url == "https://www.example.com/news/articles/abc123"
    assert a.published_at == datetime(2026, 11, 12, 9, 15, tzinfo=timezone.utc)
    assert a.text_or_abstract.startswith("Policymakers kept")


def test_rss_guardian_style():
    arts = parse_feed(fixture("rss_guardian_style.xml"), "guardian")
    assert len(arts) == 2
    assert arts[0].url.endswith("central-bank-rates-hold?page=2")
    assert arts[0].text_or_abstract == "The decision & its timing surprised few. Second paragraph with a link ."


def test_rss_garbage_raises():
    with pytest.raises(ValueError):
        parse_feed(b"<html>not a feed", "x")


def test_fetch_feed_http_error(client):
    with pytest.raises(httpx.HTTPStatusError):
        fetch_feed(client, "npr", "https://feeds.npr.org/1004/rss.xml")


def test_nyt_parse_filters_and_normalises():
    arts = parse_top_stories(__import__("json").loads(fixture("nyt_topstories_world.json")))
    assert len(arts) == 1  # interactive and headline-less promo dropped
    a = arts[0]
    assert a.source_id == "nyt" and a.section == "world"
    assert a.url == "https://www.nytimes.com/2026/11/12/world/europe/central-bank-rates.html"
    assert a.published_at == datetime(2026, 11, 12, 10, 1, 12, tzinfo=timezone.utc)


def test_nyt_fetch_dedupes_across_sections(client):
    arts = fetch_top_stories(client, "test-nyt", ["world", "business"])
    assert len(arts) == 1


def test_fred_latest_skips_missing_values():
    p = parse_fred_latest(__import__("json").loads(fixture("fred_sp500.json")), "SPX")
    assert p.date == date(2026, 11, 10)
    assert p.close == 6100.0
    assert p.change_pct == 1.67


def test_fred_empty():
    assert parse_fred_latest({"observations": [{"date": "2026-11-11", "value": "."}]}, "SPX") is None


def test_fred_fetch(client):
    pts = fetch_fred_closes(client, "test-fred", [{"symbol": "SPX", "fred_series": "SP500"}])
    assert [(p.symbol, p.source_id) for p in pts] == [("SPX", "fred")]
