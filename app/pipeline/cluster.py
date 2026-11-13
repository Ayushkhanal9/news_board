"""Group articles about the same event into stories, then score them.

Week-1 version: rare-word overlap between headlines plus keyword tags. Words
are weighted by how rare they are in the day's articles (IDF), so shared names
like "Jensen Huang" count for much more than "talks" or "Ukraine". The plan
replaces this with embeddings + Claude breaking ties; keep the `cluster()`
signature so callers don't change.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.models import Article
from app.pipeline.tagging import Tags, tag

STOPWORDS = set("""
a an the and or but of to in on at for from by with as is are was were be been
it its this that these those after over into about than amid says say said new
how why what who will can could would may might not no up out more most his her
their they he she we you your our live latest news us has have had just get gets
monday tuesday wednesday thursday friday saturday sunday briefing updates know don
""".split())

MERGE = 0.4     # weighted overlap to treat two headlines as the same event (tuned on 2026-11-12's 230 articles)
RELATED = 0.25  # looser: same thread, so the five shouldn't show both
STEM = 6        # crude stemming: "departed"/"departure" -> "depart", "Ukrainian" -> "ukrain"

# Headlines that ask or explain rather than report make poor leads.
NOT_A_REPORT = re.compile(r"\?\s*$|^(who|what|why|how|when|where|is|are|can|will|should)\b|"
                          r"\b(explained|explainer|analysis|opinion|what we know|what's next|live|"
                          r"a look at|inside|rise and fall|takeaways|briefing|as it happened)\b", re.IGNORECASE)


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower().replace("’", "'").replace("'s", ""))
    return {w[:STEM] for w in words if len(w) > 2 and w not in STOPWORDS}


def as_utc(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; everything we store is UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class StoryDraft:
    articles: list[Article] = field(default_factory=list)
    toks: list[set[str]] = field(default_factory=list)
    score: float = 0.0
    tags: Tags = field(default_factory=Tags)
    idf: dict[str, float] = field(default_factory=dict, repr=False)

    @property
    def lead(self) -> Article:
        return self.articles[0]

    @property
    def source_ids(self) -> list[str]:
        return sorted({a.source_id for a in self.articles})

    def similarity(self, other: "StoryDraft") -> float:
        return max(overlap(a, b, self.idf) for a in self.toks for b in other.toks)


def overlap(a: set[str], b: set[str], idf: dict[str, float]) -> float:
    """IDF-weighted overlap coefficient; needs at least two shared words."""
    shared = a & b
    if len(shared) < 2:
        return 0.0
    weight = lambda ts: sum(idf.get(t, 1.0) for t in ts)  # noqa: E731
    return weight(shared) / min(weight(a), weight(b))


def cluster(articles: list[Article], tiers: dict[str, int], now: datetime,
            tags_cfg: dict | None = None) -> list[StoryDraft]:
    for a in articles:
        a.published_at = as_utc(a.published_at)
    toks = {id(a): tokens(a.title) for a in articles}
    df = Counter(t for ts in toks.values() for t in ts)
    n = len(articles)
    idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}

    # best tier first, then newest, so each story's lead is its best article
    ordered = sorted(articles, key=lambda a: (tiers.get(a.source_id, 3), -a.published_at.timestamp()))
    stories: list[StoryDraft] = []
    for art in ordered:
        t = toks[id(art)]
        best, best_sim = None, 0.0
        for s in stories:
            sim = max(overlap(t, other, idf) for other in s.toks)
            if sim > best_sim:
                best, best_sim = s, sim
        if best is not None and best_sim >= MERGE:
            best.articles.append(art)
            best.toks.append(t)
        else:
            stories.append(StoryDraft(articles=[art], toks=[t], idf=idf))

    for s in stories:
        _lead_with_core(s)
        if tags_cfg:
            others = " ".join(a.title for a in s.articles[1:])
            s.tags = tag(s.lead.title, f"{s.lead.text_or_abstract} {others}", tags_cfg)
        s.score = score(s, tiers, now, use_tags=bool(tags_cfg))
    stories.sort(key=lambda s: s.score, reverse=True)
    return stories


def _lead_with_core(s: StoryDraft) -> None:
    """Lead with a reporting headline (not a question or explainer) that is
    closest to the rest of the cluster: the core report, not the newest
    follow-up. Ties keep tier-then-newest order."""
    if len(s.articles) < 2:
        return
    def jac(a: set[str], b: set[str]) -> float:  # weighted Jaccard: long headlines don't win by length
        w = lambda ts: sum(s.idf.get(t, 1.0) for t in ts)  # noqa: E731
        return w(a & b) / (w(a | b) or 1.0)
    centrality = [sum(jac(t, o) for o in s.toks if o is not t) for t in s.toks]
    reports = [not NOT_A_REPORT.search(a.title) for a in s.articles]
    order = sorted(range(len(s.articles)), key=lambda i: (not reports[i], -centrality[i]))
    s.articles = [s.articles[i] for i in order]
    s.toks = [s.toks[i] for i in order]


def score(s: StoryDraft, tiers: dict[str, int], now: datetime, use_tags: bool = False) -> float:
    """Placeholder impact score: breadth of coverage dominates, then the
    reader's topics and regions, source tier and freshness. Stories that touch
    none of the reader's topics, regions or tracked places sink."""
    outlets = len(s.source_ids)
    depth = min(len(s.articles) - outlets, 4) * 0.5  # follow-ups from the same outlet count a little
    best_tier = min(tiers.get(sid, 3) for sid in s.source_ids)
    newest = max(a.published_at for a in s.articles)
    hours_old = max((now - newest).total_seconds() / 3600, 0)
    base = outlets * 3.0 + depth + (4 - best_tier) * 0.5 + max(0.0, 2.0 - hours_old / 12)
    if not use_tags:
        return base
    t = s.tags
    return (base + 2.0 * bool(t.topics) + 1.0 * bool(t.regions) + 0.5 * bool(t.places)
            - 3.0 * (not t.relevant) - 2.0 * t.skip)


def pick_distinct(drafts: list[StoryDraft], k: int) -> list[StoryDraft]:
    """Top k stories, skipping any closely related to one already picked."""
    picked: list[StoryDraft] = []
    for d in drafts:
        if all(d.similarity(p) < RELATED for p in picked):
            picked.append(d)
        if len(picked) == k:
            break
    return picked
