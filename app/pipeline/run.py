"""Orchestrate one edition. Each source fails on its own; the run still
publishes what it has, with a banner naming what's missing.

    uv run python -m app.pipeline.run [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlmodel import Session, delete, select

from app.db import engine, init_db
from app.models import Article, Edition, Event, MarketPoint, Source, SourceKind, Story
from app.pipeline import editorial, predictions, sections
from app.pipeline.assemble import build, clock, story_json, word_count
from app.pipeline.cluster import StoryDraft, as_utc, cluster
from app.pipeline.flow import disclosure, method_note, write_flow
from app.pipeline.gather import RawArticle, RawMarketPoint, http_client
from app.pipeline.gather.hiring import fetch_hiring_pulse
from app.pipeline.gather.markets import fetch_series, fetch_stock, to_points
from app.pipeline.gather.nyt_api import fetch_top_stories
from app.pipeline.gather.rss import fetch_feed
from app.pipeline.render import render_edition
from app.pipeline.tagging import hits
from app.settings import ROOT, calendar, config, env, tz

log = logging.getLogger("brief")
RETENTION_DAYS = 30
DEFAULT_HISTORY_DAYS = 400
EARLIEST_HOUR = 4   # scheduled builds start at 4 a.m. ET; the news window is the 24 hours before the build


def window(now_local: datetime) -> tuple[datetime, datetime]:
    """Last 24 hours; on Mondays, back to Friday morning."""
    hours = 72 if now_local.weekday() == 0 else 24
    return now_local - timedelta(hours=hours), now_local


# ---- sources and calendar -------------------------------------------------------

def seed_sources(s: Session, cfg: dict, cal: dict) -> None:
    src = cfg["sources"]
    rows = [Source(id="nyt", name=src["nyt"]["name"], kind=SourceKind.api,
                   url="https://www.nytimes.com", tier=src["nyt"]["tier"], owner="nyt")]
    rows += [Source(id=f["id"], name=f["name"], kind=SourceKind.paper, url=f["url"],
                    tier=f.get("tier", 3), owner=f["id"]) for f in src["rss"]]
    rows.append(Source(id="fred", name="FRED (St. Louis Fed)", kind=SourceKind.primary,
                       url="https://fred.stlouisfed.org", tier=1, owner="fred"))
    rows += [Source(id=f["id"], name=f["name"], kind=SourceKind.paper, url=f["url"], tier=f.get("tier", 3),
                    owner=f.get("owner", f["id"])) for f in src.get("ai_rss", [])]
    rows += [Source(id=f["id"], name=f["name"], kind=SourceKind.newsletter, url=f["url"], tier=f.get("tier", 4),
                    owner=f["id"]) for f in src.get("longreads", [])]
    rows.append(Source(id="hn", name="Hacker News", kind=SourceKind.api, url="https://news.ycombinator.com", tier=4, owner="hn"))
    rows.append(Source(id="alphavantage", name="Alpha Vantage", kind=SourceKind.api, url="https://www.alphavantage.co", tier=2, owner="alphavantage"))
    rows += [Source(id=c["id"], name=c["name"], kind=SourceKind.primary, url=c["url"], tier=1, owner=c["id"])
             for c in cal.get("sources", [])]
    for r in rows:
        s.merge(r)
    s.commit()


def load_calendar(s: Session, cal: dict) -> None:
    """Upsert config/calendar.yaml into the event table, keyed by (date, title)."""
    why_texts = cal.get("why", {})
    for ev in cal.get("events", []):
        day = ev["date"] if isinstance(ev["date"], date) else date.fromisoformat(str(ev["date"]))
        why = why_texts.get(ev.get("why"), ev.get("why") or "")
        row = s.exec(select(Event).where(Event.date == day, Event.title == ev["title"])).first()
        row = row or Event(date=day, title=ev["title"])
        row.category = ev.get("category")
        row.why = f"{ev['note']}. {why}".strip() if ev.get("note") else why
        row.source_id = ev.get("source")
        s.add(row)
    s.commit()


# ---- gather and store -------------------------------------------------------

def gather(client: httpx.Client, cfg: dict, warnings: list[str],
           today: date, weekly: bool = False) -> tuple[list[RawArticle], list[RawMarketPoint]]:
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
        warnings.append("NYT Top Stories off: add NYT_API_KEY to .env")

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

    failed = []
    for spec in src.get("markets", {}).get("series", []):
        start = today - timedelta(days=spec.get("history_days", DEFAULT_HISTORY_DAYS))
        try:
            rows, source_id = fetch_series(client, spec, start)
            points += to_points(spec["symbol"], rows, source_id)
        except Exception:  # noqa: BLE001
            failed.append(spec["name"])
            log.exception("%s failed", spec["symbol"])
    if failed:
        warnings.append(f"Market data failed: {', '.join(failed)}")

    extra = list(src.get("ai_rss", [])) + (list(src.get("longreads", [])) if weekly else [])
    quiet_failures = []
    for feed in extra:
        if not feed.get("enabled", True):
            continue
        try:
            got = fetch_feed(client, feed["id"], feed["url"])
            articles += got
            log.info("%s: %d articles", feed["id"], len(got))
        except Exception:  # noqa: BLE001
            quiet_failures.append(feed["name"])
            log.exception("%s failed", feed["id"])

    if key := env("MARKET_DATA_API_KEY"):
        for i, ticker in enumerate(cfg.get("watchlist", [])):
            if i:
                time.sleep(1.5)  # Alpha Vantage's free tier refuses more than about one request a second
            try:
                points += to_points(ticker, fetch_stock(client, ticker, key), "alphavantage")
            except Exception:  # noqa: BLE001
                quiet_failures.append(f"{ticker} price")
                log.exception("%s failed", ticker)
    try:
        points += fetch_hiring_pulse(client)
    except Exception:  # noqa: BLE001
        quiet_failures.append("AI hiring pulse")
        log.exception("hiring pulse failed")
    if quiet_failures:
        warnings.append(f"Not fetched: {', '.join(quiet_failures)}")
    log.info("markets: %d points", len(points))
    return articles, points


def store(s: Session, articles: list[RawArticle], points: list[RawMarketPoint]) -> int:
    known = {art.url: art for art in s.exec(select(Article)).all()}
    new_urls: set[str] = set()
    added = 0
    for a in articles:
        prior = known.get(a.url)
        if prior is not None:
            if a.text_or_abstract and prior.text_or_abstract != a.text_or_abstract:
                prior.text_or_abstract = a.text_or_abstract  # feeds revise their summaries
                s.add(prior)
            continue
        if a.url in new_urls:
            continue
        new_urls.add(a.url)
        s.add(Article(source_id=a.source_id, url=a.url, title=a.title, published_at=a.published_at,
                      text_or_abstract=a.text_or_abstract, section=a.section))
        added += 1

    symbols = {p.symbol for p in points}
    existing = {}
    if symbols:
        for m in s.exec(select(MarketPoint).where(MarketPoint.symbol.in_(symbols))).all():
            existing[(m.symbol, m.date, getattr(m.session, "value", m.session))] = m
    for p in points:
        key = (p.symbol, p.date, p.session)
        row = existing.get(key)
        if row is None:
            row = MarketPoint(symbol=p.symbol, date=p.date, close=p.close, change_pct=p.change_pct,
                              session=p.session, source_id=p.source_id)
            existing[key] = row
        else:
            row.close, row.source_id = p.close, p.source_id
            if p.change_pct is not None:  # the first point of a fetch has no previous day
                row.change_pct = p.change_pct
        s.add(row)
    s.commit()
    return added


def save_stories(s: Session, edition_date: date, drafts: list[StoryDraft], data: dict) -> None:
    """Keep the stories this edition shows; re-runs replace the day's rows."""
    shown = {st["url"] for st in data["five"] + data["stories"]}
    for card in data["regions"]:
        shown |= {card["story"]["url"], *(m["url"] for m in card["more"])}
    s.exec(delete(Story).where(Story.edition_date == edition_date))
    for d in drafts:
        if d.lead.url in shown:
            region = (d.tags.regions or d.tags.places or [None])[0]
            s.add(Story(edition_date=edition_date, title=d.lead.title, region=region, topics=d.tags.topics,
                        impact_score=round(d.score, 3), article_ids=[a.id for a in d.articles]))


def prune(s: Session, now_utc: datetime) -> None:
    cutoff = now_utc - timedelta(days=RETENTION_DAYS)
    s.exec(delete(Article).where(Article.fetched_at < cutoff))
    s.commit()


# ---- one edition --------------------------------------------------------------

def run(edition_date: date | None = None, client: httpx.Client | None = None,
        now_local: datetime | None = None, eng=None, out_dir=None, llm=None,
        http: httpx.Client | None = None, mode: str | None = None) -> Edition:
    """`client` fetches sources. `http` is the DeepSeek client and `llm` an
    Anthropic client for the big picture; tests pass fakes. `mode` forces
    "daily" or "weekly"; by default Sunday's edition is the week in review."""
    cfg, cal = config(), calendar()
    now_local = now_local or datetime.now(tz())
    edition_date = edition_date or now_local.date()
    weekly = mode == "weekly" or (mode is None and edition_date.weekday() == 6)
    eng = eng or engine()
    init_db(eng)
    warnings: list[str] = []
    llm_cfg, tags_cfg = cfg.get("llm", {}), cfg.get("tags", {})

    with Session(eng) as s:
        seed_sources(s, cfg, cal)
        load_calendar(s, cal)
        own_client = client is None
        client = client or http_client()
        try:
            articles, points = gather(client, cfg, warnings, now_local.date(), weekly)
        finally:
            if own_client:
                client.close()
        added = store(s, articles, points)
        log.info("stored %d new articles, %d market points", added, len(points))

        start, end = window(now_local)
        start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        sources = {src.id: src for src in s.exec(select(Source)).all()}
        tiers = {k: v.tier for k, v in sources.items()}
        news_ids = {"nyt"} | {f["id"] for f in cfg["sources"]["rss"]}
        ai_ids = {f["id"] for f in cfg["sources"].get("ai_rss", [])}
        ai_words = tags_cfg.get("topics", {}).get("ai_tech", {}).get("keywords", [])
        in_window = [a for a in s.exec(select(Article)).all() if start_utc <= as_utc(a.published_at) <= end_utc]
        arts = [a for a in in_window if a.source_id in news_ids]
        ai_arts = [a for a in in_window if a.source_id in ai_ids or (a.source_id in news_ids and hits(a.title, ai_words))]
        drafts = cluster(arts, tiers, end_utc, tags_cfg)
        ai_drafts = cluster(ai_arts, tiers, end_utc, tags_cfg)
        window_text = f"{start:%a} {clock(start)} to {end:%a} {clock(end)} ET"

        data = build(s, cfg, edition_date=edition_date, now_local=now_local, window_text=window_text,
                     drafts=drafts, n_articles=len(arts), warnings=warnings)
        today = now_local.date()
        mcfg = cfg["sources"].get("markets", {})
        pool = [story_json(d, sources, tags_cfg) for d in drafts[:60] + ai_drafts[:30]]
        data["mode"] = "weekly" if weekly else "daily"
        data["sparks"] = sections.sparks_json(s, mcfg, today)
        data["ratepath"] = sections.ratepath_json(s, mcfg, data["rates"], today)
        data["watchlist"] = sections.watchlist_json(s, cfg, pool, today)
        data["facts"] += sections.watchlist_facts(data["watchlist"])
        ai_list = sections.ai_items(ai_drafts, sources, tags_cfg)
        spots, active = sections.hotspot_inputs(s, cfg, start_utc, end_utc, news_ids)
        applied = predictions.apply_answers(s)
        settled = predictions.resolve(s, today)
        asked = predictions.generate(s, cfg, today)
        log.info("calls: %d answers applied, %d settled, %d new", applied, settled, asked)
        taught = sections.taught_titles(s)
        cards = data["regions"]
        week, reads = (sections.week_stories(s, edition_date), sections.long_reads(s, cfg, end_utc)) if weekly else ([], [])

        # ---- the written sections, in parallel (none of them touches the database)
        jobs = {"editor": lambda: editorial.editor(cards, ai_list, llm_cfg, http, five=[] if weekly else data["five"]),
                "geo": lambda: editorial.geo(active, llm_cfg, http)}
        if weekly:
            jobs["weekly"] = lambda: editorial.weekly(week, data["facts"], reads, data["date_long"], llm_cfg, http)
        else:
            jobs["flow"] = lambda: write_flow(data, cfg, client=llm, http=http)
            jobs["teach"] = lambda: editorial.teach(data, taught, llm_cfg, http)
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool_ex:
            futures = {name: pool_ex.submit(job) for name, job in jobs.items()}
            results = {name: f.result() for name, f in futures.items()}

        missing, used = [], []

        def take(name: str, title: str):
            result, meta = results[name]
            if meta.get("model"):
                used.append(meta)
            if result is None and meta.get("note"):
                missing.append(f"{title} ({meta['note']})")
            return result

        if not weekly:
            flow, flow_note = results["flow"]
            data["flow"], data["flow_note"] = flow, flow_note
            if flow:
                data["notes"].insert(len(data["notes"]) - 1, method_note(flow))
                data["disclosure"] = disclosure(data, flow["model"])
                used.append({"model": flow["model"], "tokens_in": flow["usage"]["input_tokens"],
                             "tokens_out": flow["usage"]["output_tokens"]})
                log.info("big picture: %d stories, %d paths (%s)", len(flow["events"]), len(flow["paths"]), flow["model"])
            else:
                warnings.append(flow_note)
                log.info("big picture: %s", flow_note)
            teach = take("teach", "One concept and bull/bear")
            data["concept"], data["lead"] = (teach or {}).get("concept"), (teach or {}).get("lead")
            if data["concept"]:
                data["concept"]["number"] = sections.save_concept(s, edition_date, data["concept"])

        verdict = take("editor", "Story sorting")
        if verdict is not None:
            data["regions"] = [{**card, "why": verdict["cards"][i]} for i, card in enumerate(cards) if i in verdict["cards"]]
            buckets = verdict["ai"]
            for i, line in verdict.get("five", {}).items():
                data["five"][i]["situation"] = line
        else:  # model off: keep cards whose story is tagged markets or tech, sort AI news by keyword
            data["regions"] = [card for card in cards if {"markets", "ai_tech"} & set(card["story"]["topics"])]
            buckets = sections.keyword_buckets(ai_list, cfg)
        data["regions_held"] = len(cards) - len(data["regions"])
        data["ai"] = sections.ai_json(ai_list, buckets, cfg, sections.hiring_json(s))

        grids = take("geo", "Who wants what")
        data["conflicts"] = sections.apply_grids(s, spots, active, grids, today)
        data["hotspots"] = spots

        data["weekly"] = None
        if weekly:
            data["flow_note"] = "The big picture runs Monday to Saturday."
            data["weekly"] = take("weekly", "Week in review")
            data["week_concepts"] = sections.concepts_list(s, since=edition_date - timedelta(days=6))
        data["calls"] = predictions.snapshot(s, today)
        data["concept_count"] = len(sections.taught_titles(s))

        if missing:
            warnings.append("Not written today: " + "; ".join(missing))
        data["warnings"] = list(warnings)
        tokens = sum(m["tokens_in"] + m["tokens_out"] for m in used)
        models = sorted({m["model"] for m in used})
        data["built_line"] = (f"Built from {len(arts) + len(ai_arts)} articles published {window_text}. Figures are dated "
                              "readings from FRED, the Bank of Canada and official calendars."
                              + (f" Analysis written by {' and '.join(models)} ({tokens:,} tokens) from those sources only; "
                                 "code rejects any number they don't contain." if models else ""))
        data["words"] = data["words"] + word_count(
            *(str(v) for v in (data.get("concept") or {}).values() if isinstance(v, str)),
            *(p for side in ("bull", "bear") for p in ((data.get("lead") or {}).get(side) or {}).get("points", [])),
            *(c.get("why", "") for c in data["regions"]),
            *(f"{a['wants']} {a['leverage']} {a['red_line']}" for g in data["conflicts"] for a in g.get("actors", [])),
            *(" ".join(((data.get("weekly") or {}).get("deep_dive") or {}).get("paragraphs", [])),))
        data["read_minutes"] = max(1, round(data["words"] / 230))

        save_stories(s, edition_date, drafts, data)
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
    log.info("edition %s No.%d %s (%s): %d stories, %d region cards, %d grids, %d words, %d warnings",
             edition_date, data["number"], ed.status, data["mode"], len(data["stories"]), len(data["regions"]),
             len(data["conflicts"]), data["words"], len(warnings))
    return ed


def skip_reason(now_local: datetime, eng=None) -> str | None:
    """The scheduler fires at two UTC times so one of them lands near 6:30 ET
    in both standard and daylight time; this lets the extra one do nothing,
    or retry a partial edition."""
    if now_local.hour < EARLIEST_HOUR:
        return f"it is {now_local:%H:%M} ET, before {EARLIEST_HOUR} a.m."
    init_db(eng)
    with Session(eng or engine()) as s:
        ed = s.exec(select(Edition).where(Edition.date == now_local.date())).first()
    if ed is not None and ed.status == "published":
        return f"the {now_local.date()} edition is already complete"
    return None


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    p = argparse.ArgumentParser()
    p.add_argument("--date", type=date.fromisoformat, help="edition date (default: today ET)")
    p.add_argument("--mode", choices=["daily", "weekly"], help="force the layout (default: weekly on Sundays)")
    p.add_argument("--scheduled", action="store_true",
                   help="for the scheduler: skip before 4 a.m. ET or when today's edition is already complete")
    args = p.parse_args()
    if args.scheduled and (reason := skip_reason(datetime.now(tz()))):
        print(f"Skipped: {reason}")
        return 0
    ed = run(args.date, mode=args.mode)
    print(f"Edition {ed.date} ({ed.status}) -> editions/{ed.date}.html · http://localhost:8000")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
