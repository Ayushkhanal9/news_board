"""AI hiring pulse: how many posts in Hacker News's monthly "Who is hiring?"
thread mention AI. Uses the official HN Search API (Algolia), no key."""
from __future__ import annotations

from datetime import date

import httpx

from app.pipeline.gather import RawMarketPoint, get

SEARCH = "https://hn.algolia.com/api/v1"
AI_QUERY = "AI"


def _count(client: httpx.Client, story_id: str, query: str) -> int:
    resp = get(client, f"{SEARCH}/search", params={"tags": f"comment,story_{story_id}", "query": query,
                                                    "hitsPerPage": 0})
    return int(resp.json()["nbHits"])


def fetch_hiring_pulse(client: httpx.Client, months: int = 2) -> list[RawMarketPoint]:
    """Three points per monthly thread, dated to the thread: posts, posts
    mentioning AI, and the share. Counts include replies, so compare shares."""
    resp = get(client, f"{SEARCH}/search_by_date", params={"tags": "story,author_whoishiring", "hitsPerPage": 12})
    threads = [h for h in resp.json().get("hits", []) if (h.get("title") or "").startswith("Ask HN: Who is hiring?")]
    out: list[RawMarketPoint] = []
    for hit in threads[:months]:
        day = date.fromisoformat(hit["created_at"][:10])
        total = _count(client, hit["objectID"], "")
        ai = _count(client, hit["objectID"], AI_QUERY)
        if not total:
            continue
        for symbol, value in (("HN_POSTS", total), ("HN_AI_POSTS", ai), ("HN_AI_SHARE", round(ai / total * 100, 1))):
            out.append(RawMarketPoint(symbol=symbol, date=day, close=float(value), change_pct=None, source_id="hn"))
    return out
