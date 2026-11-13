"""Orchestrate one edition. Each source fails on its own; the run still
publishes what it has, with a banner naming what's missing.

    uv run python -m app.pipeline.run [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlmodel import Session, delete, select

from app.db import engine, init_db
from app.models import Article, Edition, MarketPoint, Source, SourceKind, Story
from app.pipeline.cluster import as_utc, cluster
from app.pipeline.gather import RawArticle, RawMarketPoint, http_client
from app.pipeline.gather.markets import fetch_fred_closes
from app.pipeline.gather.nyt_api import fetch_top_stories
from app.pipeline.gather.rss import fetch_feed
from app.pipeline.render import render_edition
from app.settings import ROOT, config, env, tz

log = logging.getLogger("brief")
RETENTION_DAYS = 30


def window(now_local: datetime) -> tuple[datetime, datetime]:
    """Last 24 hours; on Mondays, back to Friday morning."""
    hours = 72 if now_local.weekday() == 0 else 24
    return now_local - timedelta(hours=hours), now_local


# ---- sources -------------------------------------------------------------

def seed_sources(s: Session, cfg: dict) -> None:
    src = cfg["sources"]
    rows = [Source(id="nyt", name=src["nyt"]["name"], kind=SourceKind.api,
                   url="https://www.nytimes.com", tier=src["nyt"]["tier"], owner="nyt")]
    rows += [Source(id=f["id"], name=f["name"], kind=SourceKind.paper, url=f["url"],
                    tier=f.get("tier", 3), owner=f["id"]) for f in src["rss"]]
    rows.append(Source(id="fred", name="FRED (St. Louis Fed)", kind=SourceKind.primary,
                       url="https://fred.stlouisfed.org", tier=1, owner="fred"))
    for r in rows:
        s.merge(r)
    s.commit()


def gather(client: httpx.Client, cfg: dict, warnings: list[str]) -> tuple[list[RawArticle], list[RawMarketPoint]]:
    src = cfg["sources"]
    articles: list[RawArticle] = []
    points: list[RawMarketPoint] = []

    if key := env("NYT_API_KEY"):
        try:
            got = fetch_top_stories(client, key, src["nyt"]["sections"])
            articles += got
            log.info("nyt: %d articles", len(got))
        except Exception as exc:  # noqa: BLE001 — one bad source must not stop the edition
            warnings.append(f"NYT Top Stories failed: {exc.__class__.__name__}")
            log.exception("nyt failed")
    else:
        warnings.append("NYT Top Stories skipped: NYT_API_KEY not set")

    for feed in src["rss"]:
        if not feed.get("enabled", True):
            continue
        try:
            got = fetch_feed(client, feed["id"], feed["url"])
            articles += got
            log.info("%s: %d articles", feed["id"], len(got))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{feed['name']} feed failed: {exc.__class__.__name__}")
            log.exception("%s failed", feed["id"])

    markets = src.get("markets", {})
    if key := env("FRED_API_KEY"):
        try:
            points = fetch_fred_closes(client, key, markets.get("indexes", []))
            log.info("fred: %d index closes", len(points))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Index closes failed: {exc.__class__.__name__}")
            log.exception("fred failed")
    else:
        warnings.append("Index closes skipped: FRED_API_KEY not set")

    return articles, points


def store(s: Session, articles: list[RawArticle], points: list[RawMarketPoint]) -> int:
    known = set(s.exec(select(Article.url)).all())
    added = 0
    for a in articles:
        if a.url in known:
            continue
        known.add(a.url)
        s.add(Article(source_id=a.source_id, url=a.url, title=a.title, published_at=a.published_at,
                      text_or_abstract=a.text_or_abstract, section=a.section))
        added += 1
    for p in points:
        existing = s.exec(select(MarketPoint).where(
            MarketPoint.symbol == p.symbol, MarketPoint.date == p.date, MarketPoint.session == p.session)).first()
        row = existing or MarketPoint(symbol=p.symbol, date=p.date, close=p.close, source_id=p.source_id)
        row.close, row.change_pct, row.session = p.close, p.change_pct, p.session
        s.add(row)
    s.commit()
    return added


# ---- build ---------------------------------------------------------------

def trim(text: str, limit: int) -> str:
    """First sentence(s) that fit, else cut at a word boundary with an ellipsis."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if end > limit // 3:
        return cut[: end + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:—-") + "…"


def build_edition_json(s: Session, cfg: dict, edition_date: date, now_local: datetime,
                       warnings: list[str]) -> dict:
    start, end = window(now_local)
    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    sources = {src.id: src for src in s.exec(select(Source)).all()}
    tiers = {k: v.tier for k, v in sources.items()}

    arts = [a for a in s.exec(select(Article)).all() if start_utc <= as_utc(a.published_at) <= end_utc]
    drafts = cluster(arts, tiers, end_utc)[: cfg.get("top_n", 10)]

    # re-runnable: replace this date's stories
    s.exec(delete(Story).where(Story.edition_date == edition_date))
    stories_json = []
    for d in drafts:
        lead = d.lead
        s.add(Story(edition_date=edition_date, title=lead.title, impact_score=round(d.score, 3),
                    article_ids=[a.id for a in d.articles]))
        one_per_outlet = {}
        for a in d.articles:
            one_per_outlet.setdefault(a.source_id, a)
        stories_json.append({
            "title": lead.title,
            "url": lead.url,
            "summary": trim(lead.text_or_abstract, 220),
            "outlets": d.source_ids,
            "links": [{"name": sources[sid].name, "url": a.url} for sid, a in sorted(one_per_outlet.items())],
            "published": as_utc(lead.published_at).astimezone(tz()).strftime("%b %-d, %-I:%M %p"),
            "score": round(d.score, 3),
        })

    names = {i["symbol"]: i["name"] for i in cfg["sources"].get("markets", {}).get("indexes", [])}
    markets_json = []
    for sym in names:
        mp = s.exec(select(MarketPoint).where(MarketPoint.symbol == sym)
                    .order_by(MarketPoint.date.desc())).first()
        if mp:
            markets_json.append({"symbol": sym, "name": names[sym], "close": mp.close,
                                 "change_pct": mp.change_pct, "date": mp.date.isoformat(),
                                 "source_id": mp.source_id})

    used = sorted({sid for st in stories_json for sid in st["outlets"]} |
                  {m["source_id"] for m in markets_json})
    words = sum(len((st["title"] + " " + st["summary"]).split()) for st in stories_json)

    prior = s.exec(select(Edition).where(Edition.date < edition_date)).all()
    return {
        "date": edition_date.isoformat(),
        "date_long": edition_date.strftime("%A, %B %-d, %Y"),
        "number": len(prior) + 1,
        "compiled": now_local.strftime("%-I:%M %p"),
        "window": f"{start.strftime('%a %-I:%M %p')} – {end.strftime('%a %-I:%M %p')} ET",
        "read_minutes": max(1, round(words / 230)),
        "words": words,
        "stories": stories_json,
        "markets": markets_json,
        "sources_line": ", ".join(sources[sid].name for sid in used) or "none",
        "warnings": list(warnings),
    }


def prune(s: Session, now_utc: datetime) -> None:
    cutoff = now_utc - timedelta(days=RETENTION_DAYS)
    s.exec(delete(Article).where(Article.fetched_at < cutoff))
    s.commit()


def run(edition_date: date | None = None, client: httpx.Client | None = None,
        now_local: datetime | None = None, eng=None, out_dir=None) -> Edition:
    cfg = config()
    now_local = now_local or datetime.now(tz())
    edition_date = edition_date or now_local.date()
    eng = eng or engine()
    init_db(eng)
    warnings: list[str] = []

    with Session(eng) as s:
        seed_sources(s, cfg)
        own_client = client is None
        client = client or http_client()
        try:
            articles, points = gather(client, cfg, warnings)
        finally:
            if own_client:
                client.close()
        added = store(s, articles, points)
        log.info("stored %d new articles, %d market points", added, len(points))

        data = build_edition_json(s, cfg, edition_date, now_local, warnings)
        html = render_edition(data)
        ed = s.get(Edition, edition_date) or Edition(date=edition_date, number=data["number"])
        ed.number, ed.html, ed.json_, ed.warnings = data["number"], html, data, warnings
        ed.status = "partial" if warnings else "published"
        ed.built_at = datetime.now(timezone.utc)
        s.add(ed)
        s.commit()
        prune(s, datetime.now(timezone.utc))
        s.refresh(ed)

    out = out_dir or ROOT / "editions"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{edition_date}.html").write_text(html)
    (out / f"{edition_date}.json").write_text(json.dumps(data, indent=2))
    log.info("edition %s No.%d %s: %d stories, %d words, %d warnings",
             edition_date, data["number"], ed.status, len(data["stories"]), data["words"], len(warnings))
    return ed


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--date", type=date.fromisoformat, help="edition date (default: today ET)")
    args = p.parse_args()
    ed = run(args.date)
    print(f"Edition {ed.date} ({ed.status}) -> editions/{ed.date}.html · http://localhost:8000")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
