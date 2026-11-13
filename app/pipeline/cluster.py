"""Group articles about the same event into stories, then score them.

Week-1 version: title-token overlap only. The plan replaces this with
embeddings + title similarity, with Claude breaking ties; keep the
`cluster()` signature so run.py doesn't change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.models import Article

STOPWORDS = set("""
a an the and or but of to in on at for from by with as is are was were be been
it its this that these those after over into about than amid says say said new
how why what who will can could would may might not no up out more most his her
their they he she we you your our live latest news us
""".split())

SIMILARITY = 0.34  # Jaccard threshold for "same event"


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower().replace("’", "'").replace("'s", ""))
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


@dataclass
class StoryDraft:
    articles: list[Article] = field(default_factory=list)
    toks: list[set[str]] = field(default_factory=list)
    score: float = 0.0

    @property
    def lead(self) -> Article:
        return self.articles[0]

    @property
    def source_ids(self) -> list[str]:
        return sorted({a.source_id for a in self.articles})


def as_utc(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; everything we store is UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def cluster(articles: list[Article], tiers: dict[str, int], now: datetime) -> list[StoryDraft]:
    for a in articles:
        a.published_at = as_utc(a.published_at)
    # best tier first, then newest, so each story's lead is its best article
    ordered = sorted(articles, key=lambda a: (tiers.get(a.source_id, 3), -a.published_at.timestamp()))
    stories: list[StoryDraft] = []
    for art in ordered:
        t = tokens(art.title)
        best, best_sim = None, 0.0
        for s in stories:
            sim = max(jaccard(t, other) for other in s.toks)
            if sim > best_sim:
                best, best_sim = s, sim
        if best is not None and best_sim >= SIMILARITY:
            best.articles.append(art)
            best.toks.append(t)
        else:
            stories.append(StoryDraft(articles=[art], toks=[t]))

    for s in stories:
        s.score = score(s, tiers, now)
    stories.sort(key=lambda s: s.score, reverse=True)
    return stories


def score(s: StoryDraft, tiers: dict[str, int], now: datetime) -> float:
    """Placeholder impact score: breadth of coverage dominates, then source
    tier and freshness. Regional/topic weighting arrives with the LLM step."""
    outlets = len(s.source_ids)
    best_tier = min(tiers.get(sid, 3) for sid in s.source_ids)
    newest = max(a.published_at for a in s.articles)
    hours_old = max((now - newest).total_seconds() / 3600, 0)
    return outlets * 3.0 + (4 - best_tier) * 0.5 + max(0.0, 2.0 - hours_old / 12)
