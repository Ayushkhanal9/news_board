"""NYT Top Stories API: headlines + abstracts only; we link out for the article."""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from app.pipeline.gather import RawArticle, clean_text, clean_url

BASE = "https://api.nytimes.com/svc/topstories/v2/{section}.json"


def fetch_top_stories(client: httpx.Client, api_key: str, sections: list[str]) -> list[RawArticle]:
    seen: set[str] = set()
    out: list[RawArticle] = []
    for section in sections:
        resp = client.get(BASE.format(section=section), params={"api-key": api_key})
        resp.raise_for_status()
        out.extend(parse_top_stories(resp.json(), seen))
    return out


def parse_top_stories(payload: dict, seen: set[str] | None = None) -> list[RawArticle]:
    seen = set() if seen is None else seen
    out = []
    for item in payload.get("results", []):
        url, title = item.get("url"), (item.get("title") or "").strip()
        if not url or not title or item.get("item_type") not in (None, "Article"):
            continue
        url = clean_url(url)
        if url in seen:
            continue
        seen.add(url)
        published = item.get("published_date") or item.get("updated_date")
        out.append(RawArticle(
            source_id="nyt",
            url=url,
            title=title,
            published_at=datetime.fromisoformat(published).astimezone(timezone.utc),
            text_or_abstract=clean_text(item.get("abstract")),
            section=item.get("section") or None,
        ))
    return out
