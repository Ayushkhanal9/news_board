"""Keyword tagging: which reader regions, topics and other places a story touches.

A stand-in for the LLM step. Keywords with a capital letter match
case-sensitively (so "US" and "AI" don't fire on "us" or "said"); lowercase
keywords ignore case. Title hits count double.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass
class Tags:
    regions: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    places: list[str] = field(default_factory=list)
    weights: dict[str, int] = field(default_factory=dict)  # key -> hit score
    in_title: list[str] = field(default_factory=list)      # keys named in the headline itself
    skip: bool = False                                     # sports, celebrity: no economic or global consequence

    @property
    def relevant(self) -> bool:
        return bool(self.regions or self.topics or self.places) and not self.skip

    @property
    def where(self) -> str | None:
        """The strongest region or place; regions win ties."""
        candidates = self.regions + self.places
        return max(candidates, key=lambda k: self.weights.get(k, 0)) if candidates else None


@lru_cache(maxsize=256)
def _patterns(keywords: tuple[str, ...]) -> tuple[re.Pattern | None, re.Pattern | None]:
    def build(words: list[str], flags: int) -> re.Pattern | None:
        if not words:
            return None
        alt = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return re.compile(rf"(?<!\w)(?:{alt})(?!\w)", flags)

    exact = [k for k in keywords if k != k.lower()]
    loose = [k for k in keywords if k == k.lower()]
    return build(exact, 0), build(loose, re.IGNORECASE)


def hits(text: str, keywords: list[str]) -> int:
    if not text:
        return 0
    return sum(len(p.findall(text)) for p in _patterns(tuple(keywords)) if p is not None)


def _rank(group: dict | None, title: str, body: str, tags: Tags) -> list[str]:
    scored = []
    for order, (key, spec) in enumerate((group or {}).items()):
        in_title = hits(title, spec["keywords"])
        n = 2 * in_title + hits(body, spec["keywords"])
        if n:
            scored.append((-n, order, key))
            tags.weights[key] = n
            if in_title:
                tags.in_title.append(key)
    return [key for _, _, key in sorted(scored)]


def tag(title: str, body: str, cfg: dict) -> Tags:
    tags = Tags()
    tags.regions = _rank(cfg.get("regions"), title, body, tags)
    tags.topics = _rank(cfg.get("topics"), title, body, tags)
    tags.places = _rank(cfg.get("places"), title, body, tags)
    skip = cfg.get("skip") or []
    tags.skip = bool(hits(title, skip) or hits(body, skip))
    return tags


def label(tags: Tags, cfg: dict, *, short: bool = True) -> str:
    """Kicker label: Tech first, then the strongest region or place, then
    economy, then world."""
    key = "short" if short else "label"
    if "ai_tech" in tags.topics:
        return cfg["topics"]["ai_tech"][key]
    if best := tags.where:
        group = "regions" if best in tags.regions else "places"
        return cfg[group][best][key]
    if "markets" in tags.topics:
        return cfg["topics"]["markets"][key]
    return "World"
