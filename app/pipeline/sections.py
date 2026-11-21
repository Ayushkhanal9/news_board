"""Data for the teaching-edition sections, built from stored rows only:
small trend lines, the rate path, the watchlist, the AI section and hiring
pulse, hotspots and the inputs for the who-wants-what grids, and the Sunday
week in review. The written parts come from editorial.py afterwards.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlmodel import Session, select

from app.models import Article, Concept, Dossier, Event, MarketPoint, Source, Story
from app.pipeline.assemble import _series, day_text, first_sentences, story_json
from app.pipeline.cluster import StoryDraft, as_utc
from app.pipeline.tagging import hits
from app.pipeline.visuals import MINUS, signed

RATE_YEARS_DAYS = 730
MAX_GRIDS = 3
AI_PER_BUCKET = 3


# ---- markets: five small one-month charts --------------------------------------

def sparks_json(s: Session, mcfg: dict, today: date) -> dict | None:
    panels = []
    for spec in mcfg.get("sparks", []):
        rows = _series(s, spec["symbol"], since=today - timedelta(days=60))
        if len(rows) < 2:
            continue
        last = rows[-1]
        month = [r for r in rows if r.date >= last.date - timedelta(days=31)]
        if len(month) < 2:
            continue
        first = month[0]
        if spec.get("kind") == "bp":
            delta = round((last.close - first.close) * 100)
            change = f"{'+' if delta > 0 else MINUS if delta < 0 else ''}{abs(delta)} bp"
            size = abs(delta) / 10  # rough scale next to % moves, only for picking the headline
        else:
            delta = (last.close - first.close) / first.close * 100
            change = signed(delta, 1)
            size = abs(delta)
        note = spec.get("up_note") if delta > 0 else spec.get("down_note") if delta < 0 else None
        panels.append({
            "symbol": spec["symbol"], "label": spec["label"],
            "value": f"{spec.get('prefix', '')}{last.close:,.2f}{spec.get('suffix', '')}",
            "change": change, "dir": "up" if delta > 0 else "down" if delta < 0 else "flat", "note": note,
            "date_text": f"{last.date:%b %-d}", "since_text": f"{first.date:%b %-d}", "size": size,
            "points": [{"date": r.date.isoformat(), "close": r.close} for r in month],
        })
    if not panels:
        return None
    top = max(panels, key=lambda p: p["size"])
    verb = "up" if top["dir"] == "up" else "down"
    return {"panels": panels,
            "headline": f"The month's biggest move: {top['label']}, {verb} {top['change'].lstrip('+' + MINUS)}",
            "caption": "One month of daily closes in each chart. The dashed line marks where the month began, "
                       "so a line above it is up on the month. One day's move matters less than the slope."}


# ---- the rate path -------------------------------------------------------------

def _steps(rows: list[MarketPoint], start: date) -> list[list]:
    """Change points from `start` on: [[date, value], ...]."""
    before = [r for r in rows if r.date <= start]
    inside = [r for r in rows if r.date > start]
    if not before and not inside:
        return []
    steps = [[start.isoformat(), (before[-1] if before else inside[0]).close]]
    for r in inside:
        if r.close != steps[-1][1]:
            steps.append([r.date.isoformat(), r.close])
    return steps


def ratepath_json(s: Session, mcfg: dict, rates: list[dict], today: date) -> dict | None:
    start = today - timedelta(days=RATE_YEARS_DAYS)
    series, fed_steps = [], []
    for cb, row in zip(mcfg.get("central_banks", []), rates):
        symbol = cb.get("high") or cb.get("rate")
        if not symbol:
            continue
        steps = _steps(_series(s, symbol), start)
        if not steps:
            continue
        main = cb["id"] == "fed"
        if main:
            fed_steps = steps
        series.append({"name": cb["name"], "label": f"{cb.get('flow', cb['name'])} {row['rate']}", "main": main, "steps": steps})
    if not fed_steps:
        return None
    nxt = s.exec(select(Event).where(Event.source_id == "fed", Event.category == "rates", Event.date >= today)
                 .order_by(Event.date)).first()
    end = max(today + timedelta(days=75), (nxt.date + timedelta(days=25)) if nxt else today)
    hikes = sum(b[1] > a[1] for a, b in zip(fed_steps, fed_steps[1:]))
    cuts = sum(b[1] < a[1] for a, b in zip(fed_steps, fed_steps[1:]))
    tip = "The shaded band is the future; the dashed line is the next Fed decision."
    caption = f"Two years of policy rates. Since {start:%b %Y} the Fed has cut {cuts} time{'s' if cuts != 1 else ''} and raised {hikes} time{'s' if hikes != 1 else ''}"
    if len(fed_steps) > 1:
        last_up = fed_steps[-1][1] > fed_steps[-2][1]
        caption += f"; its last move was a {'hike' if last_up else 'cut'} on {day_text(date.fromisoformat(fed_steps[-1][0]), today)}"
        headline = "The Fed is raising rates" if last_up else "The Fed is cutting rates"
    else:
        headline = "The Fed has held rates for two years"
    caption += "."
    two_year = None
    two = _series(s, "UST2Y", since=today - timedelta(days=30))
    fed_low = _series(s, next((cb["low"] for cb in mcfg.get("central_banks", []) if cb["id"] == "fed" and cb.get("low")), ""))
    if two:
        v, hi = two[-1].close, fed_steps[-1][1]
        lo = fed_low[-1].close if fed_low else hi
        if v > hi:
            read = "above the Fed's range, so bond traders are pricing higher rates ahead"
            headline += ", and markets expect more"
        elif v < lo:
            read = "below the Fed's range, so bond traders are pricing cuts ahead"
            headline += ", but markets expect cuts"
        else:
            read = "inside the Fed's range, so bond traders expect rates to stay about here"
        two_year = {"value": v, "label": f"2-yr yield {v:.2f}%"}
        caption += (f" The 2-year Treasury yield ({v:.2f}% on {two[-1].date:%b %-d}) is roughly where traders think the "
                    f"Fed's rate will average over two years. It sits {read}.")
    tip = ("The 2-year yield stands in for futures pricing, which has no free official feed. "
           "The shaded band is the future; the dashed line is the next Fed decision.")
    decisions = [f"{row['name']} {row['next']['date']}" for row in rates if row.get("next")]
    return {"start": start.isoformat(), "today": today.isoformat(), "end": end.isoformat(), "series": series,
            "next": {"date": nxt.date.isoformat(), "label": f"Fed decides {nxt.date:%b %-d}"} if nxt else None,
            "two_year": two_year, "headline": headline, "caption": caption, "tip": tip,
            "decisions": "Next decisions: " + " · ".join(decisions) + "." if decisions else ""}


# ---- watchlist -----------------------------------------------------------------

def watchlist_json(s: Session, cfg: dict, stories: list[dict], today: date) -> dict | None:
    names = cfg.get("watchlist_names", {})
    rows_out, priced = [], 0
    for ticker in cfg.get("watchlist", []):
        spec = names.get(ticker, {"name": ticker, "keywords": [ticker]})
        rows = _series(s, ticker, since=today - timedelta(days=60))
        item = {"ticker": ticker, "name": spec["name"], "price": None, "change": None, "dir": "flat",
                "date_text": None, "points": [], "month": None}
        if len(rows) >= 2 and (today - rows[-1].date).days <= 7:
            last, prev = rows[-1], rows[-2]
            day = (last.close - prev.close) / prev.close * 100
            month = [r for r in rows if r.date >= last.date - timedelta(days=31)]
            item.update(price=f"${last.close:,.2f}", change=signed(day), dir="up" if day > 0 else "down" if day < 0 else "flat",
                        date_text=f"{last.date:%b %-d}", points=[{"date": r.date.isoformat(), "close": r.close} for r in month],
                        month=signed((last.close - month[0].close) / month[0].close * 100, 1) if len(month) > 1 else None)
            priced += 1
        touching = [st for st in stories if hits(st["title"], spec["keywords"])]
        item["stories"] = [{"title": st["title"], "url": st["url"]} for st in touching[:2]]
        item["more"] = max(len(touching) - 2, 0)
        rows_out.append(item)
    if not rows_out:
        return None
    return {"rows": rows_out, "priced": priced,
            "note": None if priced else "Prices are off: add a free Alpha Vantage key as MARKET_DATA_API_KEY in .env."}


def watchlist_facts(watch: dict | None) -> list[dict]:
    out = []
    for r in (watch or {}).get("rows", []):
        if r["price"]:
            short = f"{r['ticker']} {r['change']}"
            out.append({"id": r["ticker"], "short": short, "sub": f"{short} · {r['date_text']}",
                        "text": f"{r['name']} ({r['ticker']}) stock: {r['price']}, {r['change']} on the day ({r['date_text']})"})
    return out


# ---- AI and your field -----------------------------------------------------------

def hiring_json(s: Session) -> dict | None:
    share = _series(s, "HN_AI_SHARE")
    if not share:
        return None
    posts = {r.date: r.close for r in _series(s, "HN_POSTS")}
    ai = {r.date: r.close for r in _series(s, "HN_AI_POSTS")}
    last = share[-1]
    text = (f"{ai.get(last.date, 0):.0f} of {posts.get(last.date, 0):.0f} posts in Hacker News's {last.date:%B} "
            f"\"Who is hiring?\" thread mention AI ({last.close:.0f}%)")
    direction = "flat"
    if len(share) > 1:
        prev = share[-2]
        diff = last.close - prev.close
        direction = "up" if diff > 1 else "down" if diff < -1 else "flat"
        text += f", {'up from' if diff > 1 else 'down from' if diff < -1 else 'about the same as'} {prev.close:.0f}% in {prev.date:%B}"
    return {"text": text + ".", "dir": direction,
            "source": {"name": "HN Search API", "url": "https://news.ycombinator.com/submitted?id=whoishiring"}}


def keyword_buckets(items: list[dict], cfg: dict) -> dict[int, str]:
    """Fallback sorting when the model is off: first bucket whose keywords hit the headline."""
    out = {}
    for i, st in enumerate(items):
        for key, spec in cfg.get("ai_section", {}).get("buckets", {}).items():
            if hits(st["title"], spec["keywords"]):
                out[i] = key
                break
    return out


def ai_json(items: list[dict], assignment: dict[int, str], cfg: dict, hiring: dict | None) -> dict | None:
    grouped = defaultdict(list)
    for i, st in enumerate(items):
        bucket = assignment.get(i, "skip")
        if bucket != "skip":
            grouped[bucket].append({"title": st["title"], "url": st["url"], "outlets": [link["name"] for link in st["links"]]})
    buckets = [{"key": key, "label": spec["label"], "items": grouped[key][:AI_PER_BUCKET]}
               for key, spec in cfg.get("ai_section", {}).get("buckets", {}).items() if grouped.get(key)]
    if not buckets and not hiring:
        return None
    return {"buckets": buckets, "hiring": hiring}


# ---- geopolitics -----------------------------------------------------------------

def hotspot_inputs(s: Session, cfg: dict, start_utc: datetime, end_utc: datetime, news_sources: set[str]) -> tuple[list[dict], list[dict]]:
    """(every hotspot with today's coverage count, the busiest few with their
    recent articles and previous grid for the who-wants-what step)."""
    sources = {src.id: src for src in s.exec(select(Source)).all()}
    since = end_utc - timedelta(days=14)
    recent = [a for a in s.exec(select(Article).where(Article.published_at >= since)).all()
              if a.source_id in news_sources and as_utc(a.published_at) <= end_utc]
    spots, active = [], []
    for key, spec in cfg.get("hotspots", {}).items():
        mine = sorted((a for a in recent if hits(a.title, spec["keywords"])), key=lambda a: a.published_at, reverse=True)
        today_arts = [a for a in mine if as_utc(a.published_at) >= start_utc]
        outlets = len({sources[a.source_id].owner or a.source_id for a in today_arts})
        spots.append({"key": key, "label": spec["label"], "conflict": spec["conflict"], "lat": spec["lat"], "lon": spec["lon"],
                      "moves": spec["moves"], "side": spec.get("side"), "outlets": outlets, "articles": len(today_arts),
                      "impact": None})
        if len(today_arts) >= 2:
            previous = s.get(Dossier, key)
            active.append({"key": key, "conflict": spec["conflict"], "outlets": outlets,
                           "previous": previous.body if previous else None,
                           "articles": [{"title": a.title, "text": first_sentences(a.text_or_abstract, 1, 32),
                                         "source": sources[a.source_id].name, "url": a.url,
                                         "day": f"{as_utc(a.published_at):%b %-d}"} for a in mine[:14]]})
    active.sort(key=lambda a: -a["outlets"])
    return spots, active[:MAX_GRIDS]


def apply_grids(s: Session, spots: list[dict], active: list[dict], grids: dict | None, today: date) -> list[dict]:
    """Size the map's dots, save each new grid as the standing dossier, and
    return the grids to show (new ones, else the stored one for an active spot)."""
    shown = []
    by_key = {sp["key"]: sp for sp in spots}
    for spec in active:
        sp = by_key[spec["key"]]
        grid = (grids or {}).get(spec["key"])
        if grid:
            body = {**grid, "updated": today.isoformat()}
            row = s.get(Dossier, spec["key"]) or Dossier(key=spec["key"], updated=today)
            row.updated, row.body = today, body
            s.add(row)
        else:
            body = spec.get("previous")
        if body:
            sp["impact"] = body.get("market_impact")
            shown.append({"key": spec["key"], "conflict": sp["conflict"], "label": sp["label"], "moves": sp["moves"],
                          "fresh": bool(grid), "updated_text": day_text(date.fromisoformat(body["updated"]), today), **body})
        else:
            sp["impact"] = 2 if sp["outlets"] >= 3 else 1  # no grid yet: size by coverage
    for sp in spots:  # covered today but outside the grid limit: still show it as live
        if sp["impact"] is None and sp["articles"] >= 2:
            sp["impact"] = 1
    s.commit()
    return shown


# ---- concepts ------------------------------------------------------------------

def taught_titles(s: Session) -> list[str]:
    return [c.title for c in s.exec(select(Concept).order_by(Concept.date)).all()]


def save_concept(s: Session, day: date, concept: dict) -> int:
    row = s.exec(select(Concept).where(Concept.date == day)).first() or Concept(date=day, title=concept["title"])
    row.title, row.body = concept["title"], concept
    s.add(row)
    s.commit()
    return len(s.exec(select(Concept)).all())


def concepts_list(s: Session, since: date | None = None) -> list[dict]:
    q = select(Concept).order_by(Concept.date.desc())
    if since:
        q = q.where(Concept.date >= since)
    return [{"date": c.date.isoformat(), "date_text": f"{c.date:%a %b %-d}", "title": c.title, **{k: v for k, v in c.body.items() if k != "title"}}
            for c in s.exec(q).all()]


# ---- Sunday inputs ---------------------------------------------------------------

def week_stories(s: Session, edition_date: date, limit: int = 22) -> list[dict]:
    rows = s.exec(select(Story).where(Story.edition_date > edition_date - timedelta(days=7),
                                      Story.edition_date <= edition_date)).all()
    merged: dict[str, dict] = {}
    for st in rows:
        m = merged.setdefault(st.title, {"title": st.title, "score": 0.0, "dates": set(), "article_ids": []})
        m["score"] = max(m["score"], st.impact_score)
        m["dates"].add(st.edition_date)
        m["article_ids"] += [i for i in st.article_ids if i not in m["article_ids"]]
    ranked = sorted(merged.values(), key=lambda m: m["score"] + 1.5 * (len(m["dates"]) - 1), reverse=True)[:limit]
    sources = {src.id: src for src in s.exec(select(Source)).all()}
    out = []
    for m in ranked:
        arts = [a for a in (s.get(Article, i) for i in m["article_ids"][:6]) if a]
        if not arts:
            continue
        texts = [t for t in dict.fromkeys(first_sentences(a.text_or_abstract, 2, 45) for a in arts) if t]
        out.append({"title": m["title"], "url": arts[0].url, "days": ", ".join(f"{d:%a}" for d in sorted(m["dates"])),
                    "texts": texts, "links": [{"name": sources[a.source_id].name, "url": a.url} for a in arts[:3]]})
    return out


def long_reads(s: Session, cfg: dict, now_utc: datetime, limit: int = 12) -> list[dict]:
    ids = {f["id"]: f["name"] for f in cfg["sources"].get("longreads", [])}
    since = now_utc - timedelta(days=14)
    arts = s.exec(select(Article).where(Article.source_id.in_(ids), Article.published_at >= since)
                  .order_by(Article.published_at.desc())).all()
    return [{"title": a.title, "url": a.url, "source": ids[a.source_id], "text": first_sentences(a.text_or_abstract, 2, 40),
             "published": f"{as_utc(a.published_at):%b %-d}"} for a in arts[:limit]]


def ai_items(drafts: list[StoryDraft], sources: dict, tags_cfg: dict, limit: int = 16) -> list[dict]:
    return [story_json(d, sources, tags_cfg) for d in drafts[:limit]]


def utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)
