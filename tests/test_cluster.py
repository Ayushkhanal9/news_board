from datetime import datetime, timedelta, timezone

from app.models import Article
from app.pipeline.cluster import cluster, pick_distinct, tokens

NOW = datetime(2026, 11, 12, 11, 30, tzinfo=timezone.utc)
TIERS = {"nyt": 3, "bbc": 3, "guardian": 3, "scmp": 3}


def art(i, src, title, hours_ago=1):
    return Article(id=i, source_id=src, url=f"https://x/{i}", title=title,
                   published_at=NOW - timedelta(hours=hours_ago))


def test_tokens_drop_stopwords_and_stem():
    assert tokens("The Fed's rate decision: what it means") == {"fed", "rate", "decisi", "means"}
    assert tokens("Ukrainian") == tokens("Ukraine")


def test_same_event_groups_and_ranks_first():
    arts = [
        art(1, "bbc", "Central bank holds rates steady as inflation cools"),
        art(2, "guardian", "Central bank keeps rates on hold as inflation eases"),
        art(3, "nyt", "Central Bank Holds Rates Steady as Inflation Cools"),
        art(4, "bbc", "Ceasefire talks resume in Geneva"),
    ]
    stories = cluster(arts, TIERS, NOW)
    assert len(stories) == 2
    assert stories[0].source_ids == ["bbc", "guardian", "nyt"]
    assert stories[1].lead.title == "Ceasefire talks resume in Geneva"


def test_rare_shared_names_merge_differently_worded_headlines():
    filler = [art(10 + i, "bbc", f"Unrelated story number {w}") for i, w in enumerate(
        ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"])]
    arts = filler + [
        art(1, "bbc", "Scandal-hit Nvidia CEO Jensen Huang quits"),
        art(2, "guardian", "Who could replace the departed Jensen Huang at Nvidia?"),
        art(3, "scmp", "Jensen Huang's departure rattles Nvidia investors", hours_ago=0.5),
    ]
    top = cluster(arts, TIERS, NOW)[0]
    assert top.source_ids == ["bbc", "guardian", "scmp"]
    assert not top.lead.title.endswith("?")  # a question never leads


def test_pick_distinct_skips_the_same_thread():
    arts = [
        art(1, "bbc", "Zelensky welcomes Europe joining Russia peace talks"),
        art(2, "scmp", "Europe to join Russia peace talks as Putin holds firm"),
        art(3, "guardian", "Ceasefire talks resume in Geneva"),
        art(4, "nyt", "Chipmaker shares slide after export curbs widen"),
    ]
    drafts = cluster(arts, TIERS, NOW)
    picked = pick_distinct(drafts, 3)
    titles = [d.lead.title for d in picked]
    assert sum("Russia peace talks" in t for t in titles) == 1


def test_naive_datetimes_from_sqlite_are_treated_as_utc():
    a = art(1, "bbc", "Something happened")
    a.published_at = a.published_at.replace(tzinfo=None)
    assert cluster([a], {}, NOW)[0].lead.published_at.tzinfo is not None
