import json
from datetime import date, datetime, timezone

import httpx
import pytest

from app.pipeline.gather import clean_text, clean_url
from app.pipeline.gather.markets import fetch_series, parse_boc_valet, parse_fred_csv, to_points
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


def test_rss_guardian_style_keeps_only_the_standfirst():
    arts = parse_feed(fixture("rss_guardian_style.xml"), "guardian")
    assert len(arts) == 2
    assert arts[0].url.endswith("central-bank-rates-hold?page=2")
    assert arts[0].text_or_abstract == "The decision & its timing surprised few."


def test_rss_garbage_raises():
    with pytest.raises(ValueError):
        parse_feed(b"<html>not a feed", "x")


def test_fetch_feed_http_error(client):
    with pytest.raises(httpx.HTTPStatusError):
        fetch_feed(client, "npr", "https://feeds.npr.org/1004/rss.xml")


def test_nyt_parse_filters_and_normalises():
    arts = parse_top_stories(json.loads(fixture("nyt_topstories_world.json")))
    assert len(arts) == 1  # interactive and headline-less promo dropped
    a = arts[0]
    assert a.source_id == "nyt" and a.section == "world"
    assert a.url == "https://www.nytimes.com/2026/11/12/world/europe/central-bank-rates.html"
    assert a.published_at == datetime(2026, 11, 12, 10, 1, 12, tzinfo=timezone.utc)


def test_nyt_fetch_dedupes_across_sections(client):
    assert len(fetch_top_stories(client, "test-nyt", ["world", "business"])) == 1


def test_fred_csv_skips_missing_days():
    rows = parse_fred_csv(fixture("fred_SP500.csv").decode())
    assert date(2026, 11, 10) not in {d for d, _ in rows}  # "." in the source
    assert rows[-1] == (date(2026, 11, 11), 7595.2)
    assert rows == sorted(rows)


def test_fred_csv_rejects_html():
    with pytest.raises(ValueError):
        parse_fred_csv("<!doctype html><html>blocked</html>")


def test_points_carry_change_vs_previous_observation():
    pts = to_points("SPX", parse_fred_csv(fixture("fred_SP500.csv").decode()), "fred")
    assert pts[0].change_pct is None
    assert pts[-1].change_pct == 1.0  # Nov 11 vs Nov 9, skipping the missing Nov 10


def test_boc_valet_skips_blank_values():
    rows = parse_boc_valet(json.loads(fixture("boc_V39079.json")), "V39079")
    assert rows[0] == (date(2026, 10, 27), 2.25)
    assert rows[-1] == (date(2026, 11, 11), 2.5)
    assert len(rows) == 4


def test_fetch_series_routes_by_provider(client):
    rows, src = fetch_series(client, {"symbol": "SPX", "fred": "SP500"}, date(2026, 10, 1))
    assert src == "fred" and rows[-1][1] == 7595.2
    rows, src = fetch_series(client, {"symbol": "BOC_ON", "boc": "V39079"}, date(2026, 10, 1))
    assert src == "boc" and rows[-1][1] == 2.5
    with pytest.raises(ValueError):
        fetch_series(client, {"symbol": "X"}, date(2026, 10, 1))
