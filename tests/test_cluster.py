from datetime import datetime, timedelta, timezone

from app.models import Article
from app.pipeline.cluster import cluster, tokens

NOW = datetime(2026, 11, 12, 11, 30, tzinfo=timezone.utc)


def art(i, src, title, hours_ago=1):
    return Article(id=i, source_id=src, url=f"https://x/{i}", title=title,
                   published_at=NOW - timedelta(hours=hours_ago))


def test_tokens_drop_stopwords():
    assert tokens("The Fed's rate decision: what it means") == {"fed", "rate", "decision", "means"}


def test_same_event_groups_and_ranks_first():
    arts = [
        art(1, "bbc", "Central bank holds rates steady as inflation cools"),
        art(2, "guardian", "Central bank keeps rates on hold as inflation eases"),
        art(3, "nyt", "Central Bank Holds Rates Steady as Inflation Cools"),
        art(4, "bbc", "Ceasefire talks resume in Geneva"),
    ]
    stories = cluster(arts, {"nyt": 3, "bbc": 3, "guardian": 3}, NOW)
    assert len(stories) == 2
    assert stories[0].source_ids == ["bbc", "guardian", "nyt"]
    assert stories[1].lead.title == "Ceasefire talks resume in Geneva"


def test_naive_datetimes_from_sqlite_are_treated_as_utc():
    a = art(1, "bbc", "Something happened")
    a.published_at = a.published_at.replace(tzinfo=None)
    assert cluster([a], {}, NOW)[0].lead.published_at.tzinfo is not None
