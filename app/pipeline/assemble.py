"""Build the edition JSON from the database. Every number on the page comes
from a stored row: market_point for markets and rates, event for the agenda,
article for the stories. render.py turns this JSON into HTML."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from app.models import Edition, Event, MarketPoint, Session_, Source
from app.pipeline.cluster import RELATED, StoryDraft, as_utc, pick_distinct
from app.pipeline.tagging import label
from app.pipeline.visuals import MINUS, signed
from app.settings import tz

FIVE = 5
AGENDA_DAYS = 28   # "Coming up" rows
LATER_DAYS = 70    # the "Later:" line
CATEGORY = {"rates": "Rates", "data": "Data"}
PENDING = ("Not in this edition yet: story of the day, peace-talk tracker, confidence labels "
           "and \"why it matters\" lines. They arrive with the Claude writing and fact-checking steps.")


# ---- text helpers -----------------------------------------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"‘'])")


def trim_words(text: str, n: int) -> str:
    words = text.split()
    if len(words) <= n:
        return text.strip()
    return " ".join(words[:n]).rstrip(",;:—-–") + "…"


def first_sentences(text: str, n: int, max_words: int) -> str:
    if not text:
        return ""
    return trim_words(" ".join(_SENTENCE_END.split(text.strip())[:n]), max_words)


def clock(dt: datetime) -> str:
    return dt.strftime("%-I:%M ") + ("a.m." if dt.hour < 12 else "p.m.")


def day_text(d: date, today: date) -> str:
    return f"{d:%b %-d}" if d.year == today.year else f"{d:%b %-d, %Y}"


def countdown(d: date, today: date) -> str:
    days = (d - today).days
    return "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"


def word_count(*texts: str) -> int:
    return sum(len(t.split()) for t in texts if t)


# ---- stories ----------------------------------------------------------------

def story_json(d: StoryDraft, sources: dict[str, Source], tags_cfg: dict) -> dict:
    lead = d.lead
    per_outlet: dict[str, object] = {}
    for a in d.articles:
        per_outlet.setdefault(a.source_id, a)
    # the lead's outlet may send no summary; borrow the first one in the cluster
    text = next((a.text_or_abstract for a in d.articles if a.text_or_abstract), "")
    return {
        "title": lead.title,
        "url": lead.url,
        "summary": first_sentences(text, 2, 45),
        "short": first_sentences(text, 2, 25),
        # what each outlet reported, for the "where it stands" line on the five
        "reports": [{"source": sources[sid].name, "title": a.title,
                     "text": first_sentences(a.text_or_abstract or "", 2, 45)}
                    for sid, a in sorted(per_outlet.items())][:4],
        "outlets": d.source_ids,
        "links": [{"name": sources[sid].name, "url": a.url} for sid, a in sorted(per_outlet.items())],
        "published": f"{as_utc(lead.published_at).astimezone(tz()):%b %-d}",
        "score": round(d.score, 3),
        "regions": d.tags.regions,
        "topics": d.tags.topics,
        "places": d.tags.places,
        "in_title": d.tags.in_title,
        "where": d.tags.where,
        "skip": d.tags.skip,
        "label": label(d.tags, tags_cfg) if tags_cfg else "World",
    }


def region_cards(stories: list[dict], taken: set[str], tags_cfg: dict) -> list[dict]:
    """One card per reader region (plus Tech & AI). A region card's story must
    be mainly about that region, name it in the headline and touch one of the
    reader's topics, so a passing mention or a sports piece doesn't fill the
    slot. Stories in (or closely related to) the five are passed in as `taken`
    and skipped; a region with nothing left gets no card."""
    groups = [("regions", key, spec["label"]) for key, spec in tags_cfg.get("regions", {}).items()]
    if "ai_tech" in tags_cfg.get("topics", {}):
        groups.append(("topics", "ai_tech", tags_cfg["topics"]["ai_tech"]["label"]))
    used, cards = set(taken), []
    for field, key, name in groups:
        def eligible(s: dict) -> bool:
            if s["url"] in taken or s["skip"] or key not in s["in_title"]:
                return False
            return key in s["topics"] if field == "topics" else (s["where"] == key and bool(s["topics"]))
        pool = [s for s in stories if eligible(s)]
        main = next((s for s in pool if s["url"] not in used), None)
        if main is None:
            continue
        used.add(main["url"])
        more = [s for s in pool if s["url"] != main["url"]][:3]
        cards.append({"key": key, "label": name, "story": main, "more": more})
    return cards


# ---- markets ----------------------------------------------------------------

def _series(s: Session, symbol: str, since: date | None = None) -> list[MarketPoint]:
    q = select(MarketPoint).where(MarketPoint.symbol == symbol, MarketPoint.session == Session_.close)
    if since:
        q = q.where(MarketPoint.date >= since)
    return list(s.exec(q.order_by(MarketPoint.date)).all())


def _tile(spec: dict, rows: list[MarketPoint]) -> dict:
    last = rows[-1]
    fmt = spec.get("format", "level")
    value = {"usd": f"${last.close:,.2f}", "pct": f"{last.close:.2f}%"}.get(fmt, f"{last.close:,.2f}")
    note = ""
    if spec["tile"] == "high52":
        if (last.date - rows[0].date).days >= 300:  # enough history to speak of a 52-week high
            year = [r for r in rows if r.date >= last.date - timedelta(days=365)]
            high = max(r.close for r in year)
            note = "at a 52-week high" if last.close >= high else f"{(high - last.close) / high * 100:.1f}% below 52-week high"
    elif len(rows) >= 2:
        prev = rows[-2].close
        if fmt == "pct":
            bp = round((last.close - prev) * 100)
            note = f"{'+' if bp > 0 else MINUS if bp < 0 else ''}{abs(bp)} bp"
        elif prev:
            change = (last.close - prev) / prev * 100
            note = signed(change, 1)
            meaning = spec.get("up_note") if change > 0 else spec.get("down_note") if change < 0 else None
            if meaning:
                note += f" ({meaning})"
    return {"label": spec["name"], "value": value, "note": note, "date_text": f"{last.date:%b %-d}"}


def markets_json(s: Session, mcfg: dict, today: date) -> dict | None:
    bars, tiles = [], []
    for spec in mcfg.get("series", []):
        if not (spec.get("bar") or spec.get("tile")):
            continue
        rows = _series(s, spec["symbol"], since=today - timedelta(days=400))
        if not rows:
            continue
        last = rows[-1]
        if spec.get("bar") and last.change_pct is not None:
            bars.append({"symbol": spec["symbol"], "name": spec["name"], "label": spec["name"],
                         "change_pct": last.change_pct, "date": last.date.isoformat(),
                         "date_text": f"{last.date:%a %b %-d}", "close": last.close,
                         "close_text": f"{last.close:,.2f}", "source_id": last.source_id})
        if spec.get("tile"):
            tiles.append(_tile(spec, rows))
    if not bars and not tiles:
        return None

    # Indexes close on different days (Asia closes first; FRED posts some a day
    # late), so label each bar with its day whenever the days differ.
    by_day: dict[str, list[dict]] = {}
    for b in bars:
        by_day.setdefault(b["date"], []).append(b)
    if len(by_day) > 1:
        for b in bars:
            b["label"] = f"{b['name']} ({date.fromisoformat(b['date']):%a})"
    bars.sort(key=lambda b: b["change_pct"], reverse=True)

    headline, caption = "Markets", ""
    if bars:
        phrases = []
        for key in sorted(by_day)[-2:]:
            group = by_day[key]
            ups = sum(b["change_pct"] > 0 for b in group)
            downs = sum(b["change_pct"] < 0 for b in group)
            mood = "green" if ups and not downs else "red" if downs and not ups else "mixed"
            phrases.append(f"{date.fromisoformat(key):%A} was {mood}.")
        headline = " ".join(phrases)
        parts = [f"{' and '.join(b['name'] for b in by_day[k])} on {date.fromisoformat(k):%a %b %-d}"
                 for k in sorted(by_day)]
        caption = "Latest daily closes: " + "; ".join(parts) + "."
        if len(bars) > 1:
            caption += (f" Best: {bars[0]['name']} {signed(bars[0]['change_pct'])}."
                        f" Worst: {bars[-1]['name']} {signed(bars[-1]['change_pct'])}.")
    latest = max(by_day) if by_day else None
    return {"bars": bars, "tiles": tiles, "headline": headline, "caption": caption, "as_of": latest}


def trend_json(s: Session, mcfg: dict, today: date) -> dict | None:
    symbol = mcfg.get("trend")
    spec = next((x for x in mcfg.get("series", []) if x["symbol"] == symbol), None)
    if not spec:
        return None
    rows = _series(s, symbol, since=today - timedelta(days=400))
    if len(rows) < 2:
        return None
    last = rows[-1]
    month = [r for r in rows if r.date >= last.date - timedelta(days=31)]
    if len(month) < 2:
        return None
    first = month[0]
    change = (last.close - first.close) / first.close * 100
    caption = (f"Daily closes, {first.date:%b %-d} to {last.date:%b %-d}. "
               "Gaps between dates are weekends and holidays, when there is no close.")
    if (last.date - rows[0].date).days >= 300:
        year = [r for r in rows if r.date >= last.date - timedelta(days=365)]
        high = max(year, key=lambda r: r.close)
        caption += f" 52-week high: {high.close:,.2f} on {high.date:%b %-d, %Y}."
    url = f"https://fred.stlouisfed.org/series/{spec['fred']}" if "fred" in spec else None
    return {
        "symbol": symbol, "name": spec["name"],
        "points": [{"date": r.date.isoformat(), "close": r.close} for r in month],
        "change_pct": round(change, 2),
        "headline": f"{spec['name']} {'up' if change >= 0 else 'down'} {abs(change):.1f}% in a month",
        "caption": caption,
        "source": {"name": "FRED", "url": url} if url else None,
    }


# ---- rates and agenda ---------------------------------------------------------

def _last_move(rows: list[MarketPoint]) -> tuple[date, float] | None:
    for i in range(len(rows) - 1, 0, -1):
        if rows[i].close != rows[i - 1].close:
            return rows[i].date, rows[i].close - rows[i - 1].close
    return None


def rates_json(s: Session, mcfg: dict, today: date) -> list[dict]:
    out = []
    for cb in mcfg.get("central_banks", []):
        row: dict = {"name": cb["name"], "rate": "—", "move": None, "move_note": "—",
                     "as_of": None, "next": None,
                     "source": {"name": cb.get("via", cb["name"]), "url": cb["url"]} if cb.get("url") else None}
        ref: list[MarketPoint] = []
        if "high" in cb:
            low, ref = _series(s, cb["low"]), _series(s, cb["high"])
            if low and ref:
                row["rate"] = f"{low[-1].close:.2f}–{ref[-1].close:.2f}%"
        elif "rate" in cb:
            ref = _series(s, cb["rate"])
            if ref:
                row["rate"] = f"{ref[-1].close:.2f}%"
        if ref:
            row["as_of"] = day_text(ref[-1].date, today)
            move = _last_move(ref)
            if move:
                d, delta = move
                row["move"] = {"dir": "hike" if delta > 0 else "cut", "date": day_text(d, today),
                               "size": f"{abs(delta):.2f} pt"}
            else:
                row["move_note"] = f"No change since {day_text(ref[0].date, today)}"
        nxt = s.exec(select(Event).where(Event.source_id == cb["id"], Event.category == "rates",
                                         Event.date >= today).order_by(Event.date)).first()
        if nxt:
            row["next"] = {"date": day_text(nxt.date, today), "in": countdown(nxt.date, today)}
        out.append(row)
    return out


def _value_text(v: float, fmt: str) -> str:
    return {"usd": f"${v:,.2f}", "pct": f"{v:.2f}%"}.get(fmt, f"{v:,.2f}")


def facts_json(s: Session, mcfg: dict, rates: list[dict], today: date) -> list[dict]:
    """Dated figures the big-picture diagram may show, each with an id. Claude
    picks facts by id and never writes a number itself."""
    facts = []
    for spec in mcfg.get("series", []):
        if not spec.get("flow"):
            continue
        rows = _series(s, spec["symbol"], since=today - timedelta(days=400))
        if not rows:
            continue
        last, prev = rows[-1], (rows[-2] if len(rows) > 1 else None)
        fmt = spec.get("format", "level")
        change = ""
        if prev and prev.close:
            if fmt == "pct":
                bp = round((last.close - prev.close) * 100)
                change = f"{'+' if bp > 0 else MINUS if bp < 0 else ''}{abs(bp)} bp"
            else:
                change = signed((last.close - prev.close) / prev.close * 100, 2 if spec.get("bar") else 1)
        # indexes are read by their daily move; everything else by its level
        short = f"{spec['flow']} {change}" if spec.get("bar") and change else f"{spec['flow']} {_value_text(last.close, fmt)}"
        facts.append({
            "id": spec["symbol"],
            "short": short,
            "sub": f"{short} · {last.date:%b %-d}",
            "text": (f"{spec['name']}: {_value_text(last.close, fmt)}"
                     + (f", {change} vs the previous reading" if change else "") + f" ({last.date:%a %b %-d})"),
        })
    for cb, row in zip(mcfg.get("central_banks", []), rates):
        if not cb.get("flow") or row["rate"] == "—":
            continue
        short = f"{cb['flow']} {row['rate']}"
        nxt = f"next decision {row['next']['date']}" if row["next"] else ""
        move = (f"last move: {row['move']['dir']} {row['move']['size']} effective {row['move']['date']}"
                if row["move"] else row["move_note"])
        facts.append({
            "id": cb["id"].upper(),
            "short": short,
            "sub": f"{short} · next {row['next']['date']}" if row["next"] else short,
            "text": f"{row['name']} policy rate {row['rate']} (as of {row['as_of']}); {move}" + (f"; {nxt}" if nxt else ""),
        })
    return facts


def agenda_json(s: Session, today: date) -> dict:
    sources = {src.id: src for src in s.exec(select(Source)).all()}
    events = s.exec(select(Event).where(Event.date >= today, Event.date <= today + timedelta(days=LATER_DAYS))
                    .order_by(Event.date)).all()
    rows, later = [], []
    for ev in events:
        if (ev.date - today).days > AGENDA_DAYS:
            later.append(f"{ev.title} ({day_text(ev.date, today)})")
            continue
        src = sources.get(ev.source_id)
        rows.append({
            "dow": f"{ev.date:%a}", "day": day_text(ev.date, today), "in": countdown(ev.date, today),
            "tag": CATEGORY.get(ev.category, (ev.category or "").title()), "title": ev.title, "why": ev.why or "",
            "good": ev.good_signal, "bad": ev.bad_signal,
            "source": {"name": src.name, "url": src.url} if src else None,
        })
    return {"rows": rows, "later": later}


# ---- the edition ----------------------------------------------------------------

def build(s: Session, cfg: dict, *, edition_date: date, now_local: datetime, window_text: str,
          drafts: list[StoryDraft], n_articles: int, warnings: list[str]) -> dict:
    tags_cfg = cfg.get("tags", {})
    mcfg = cfg["sources"].get("markets", {})
    sources = {src.id: src for src in s.exec(select(Source)).all()}
    today = now_local.date()

    stories = [story_json(d, sources, tags_cfg) for d in drafts]
    picked = pick_distinct(drafts, FIVE)
    five = [story_json(d, sources, tags_cfg) for d in picked]
    # follow-ups of a five story (same names, same thread) stay out of the region cards
    near_five = {d.lead.url for d in drafts if any(d.similarity(p) >= RELATED for p in picked)}
    regions = region_cards(stories, near_five | {st["url"] for st in five}, tags_cfg)
    markets = markets_json(s, mcfg, today)
    trend = trend_json(s, mcfg, today)
    rates = rates_json(s, mcfg, today)
    facts = facts_json(s, mcfg, rates, today)
    agenda = agenda_json(s, today)

    outlets = sorted({sid for st in stories for sid in st["outlets"]})
    data_sources = []
    if markets or trend or any(r["rate"] != "—" and r["source"] and r["source"]["name"] == "FRED" for r in rates):
        data_sources.append("FRED (St. Louis Fed)")
    if any(r["rate"] != "—" and r["source"] and r["source"]["name"] == "Bank of Canada" for r in rates):
        data_sources.append("Bank of Canada")
    calendar_names = sorted({row["source"]["name"] for row in agenda["rows"] if row["source"]})
    sources_line = ", ".join(sources[sid].name for sid in outlets) or "none"
    if data_sources:
        sources_line += ". Markets and rates: " + ", ".join(data_sources)
    if calendar_names:
        sources_line += ". Calendars: " + ", ".join(calendar_names)

    words = word_count(
        *(f"{st['title']} {st['short']}" for st in five),
        *(f"{c['story']['title']} {c['story']['summary']}" for c in regions),
        *((markets["headline"], markets["caption"]) if markets else ()),
        *((trend["headline"], trend["caption"]) if trend else ()),
        *(f"{r['title']} {r['why']}" for r in agenda["rows"]),
    )
    notes = [
        f"{n_articles} articles from {len(outlets)} outlets, published {window_text}.",
        "Stories are grouped by headline similarity, so one event worded differently by two outlets "
        "can appear twice. Labels count the outlets that carried a story; they are not checked facts.",
        "Market figures are daily closes from FRED (St. Louis Fed), each shown with its date. "
        "FRED posts some series a day or more late.",
        "Policy rates come from FRED and the Bank of Canada; a move's date is when the new rate took "
        "effect. Meeting and release dates come from each bank's and the BLS's official calendars.",
        PENDING,
    ]
    prior = s.exec(select(Edition).where(Edition.date < edition_date)).all()
    return {
        "date": edition_date.isoformat(),
        "date_long": edition_date.strftime("%A, %B %-d, %Y"),
        "number": len(prior) + 1,
        "compiled": clock(now_local),
        "kicker": cfg.get("masthead_kicker", "Daily brief"),
        "window": window_text,
        "read_minutes": max(1, round(words / 230)),
        "words": words,
        "five": five,
        "regions": regions,
        "stories": stories[: cfg.get("top_n", 10)],
        "markets": markets,
        "trend": trend,
        "rates": rates,
        "facts": facts,
        "agenda": agenda,
        "flow": None,          # filled by flow.write_flow after assembly
        "flow_note": None,
        "disclosure": None,
        "notes": notes,
        "sources_line": sources_line,
        "warnings": list(warnings),
    }
