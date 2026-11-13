"""Outlet RSS/Atom feeds over plain HTTP."""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timezone

import feedparser
import httpx

from app.pipeline.gather import RawArticle, clean_text, clean_url, get


def fetch_feed(client: httpx.Client, source_id: str, url: str) -> list[RawArticle]:
    return parse_feed(get(client, url).content, source_id)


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
            text_or_abstract=clean_text(first_paragraph(e.get("summary") or "")),
        ))
    return out


_FIRST_P = re.compile(r"<p\b[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)


def first_paragraph(summary_html: str) -> str:
    """Some feeds (The Guardian) put the standfirst plus the article's opening
    paragraphs in the description; keep only the standfirst."""
    m = _FIRST_P.search(summary_html)
    return m.group(1) if m else summary_html
