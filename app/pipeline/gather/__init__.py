"""Fetchers: one module per source. Each returns plain dataclasses; run.py
stores them. Fetchers take an httpx.Client so tests can inject fixtures."""
from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

USER_AGENT = "morning-brief/0.1 (personal news reader)"
TIMEOUT = httpx.Timeout(15.0)


def http_client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True)


def get(client: httpx.Client, url: str, *, attempts: int = 2, **kwargs) -> httpx.Response:
    """GET with one retry on dropped connections (FRED's edge drops some)."""
    for i in range(attempts):
        try:
            resp = client.get(url, **kwargs)
            resp.raise_for_status()
            return resp
        except httpx.TransportError:
            if i == attempts - 1:
                raise
            time.sleep(1.5)
    raise AssertionError("unreachable")


@dataclass
class RawArticle:
    source_id: str
    url: str
    title: str
    published_at: datetime  # timezone-aware, UTC
    text_or_abstract: str = ""
    section: str | None = None


@dataclass
class RawMarketPoint:
    symbol: str
    date: date
    close: float
    change_pct: float | None
    source_id: str
    session: str = "close"


_TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|smid$|smtyp$|cmpid$|ocid$|at_|CMP$)", re.I)


def clean_url(url: str) -> str:
    """Strip tracking parameters and fragments from a link."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


_TAGS = re.compile(r"<[^>]+>")


def clean_text(text: str | None, limit: int = 600) -> str:
    """Plain text from feed HTML; trimmed so we never store full article bodies."""
    if not text:
        return ""
    text = html.unescape(_TAGS.sub(" ", text))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]
