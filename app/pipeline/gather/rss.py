"""Outlet RSS/Atom feeds over plain HTTP."""
from __future__ import annotations

import calendar
from datetime import datetime, timezone

import feedparser
import httpx

from app.pipeline.gather import RawArticle, clean_text, clean_url


def fetch_feed(client: httpx.Client, source_id: str, url: str) -> list[RawArticle]:
    resp = client.get(url)
    resp.raise_for_status()
    return parse_feed(resp.content, source_id)


def parse_feed(content: bytes | str, source_id: str) -> list[RawArticle]:
    feed = feedparser.parse(content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"{source_id}: unreadable feed ({feed.bozo_exception})")
    out = []
    for e in feed.entries:
        link, title = e.get("link"), (e.get("title") or "").strip()
        stamp = e.get("published_parsed") or e.get("updated_parsed")
        if not link or not title or not stamp:
            continue  # undated items can't be windowed; skip them
        out.append(RawArticle(
            source_id=source_id,
            url=clean_url(link),
            title=title,
            published_at=datetime.fromtimestamp(calendar.timegm(stamp), tz=timezone.utc),
            text_or_abstract=clean_text(e.get("summary")),
        ))
    return out
