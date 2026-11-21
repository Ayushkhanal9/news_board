"""The written analysis: one concept, bull and bear cases, which region stories
matter, the AI section's sorting, the who-wants-what grids and the Sunday
week in review. Each function builds a prompt from stored stories and facts,
asks DeepSeek through llm.ask, and checks the answer in code.
"""
from __future__ import annotations

from typing import Literal

import httpx
from pydantic import BaseModel

from app.pipeline.flow import candidate_stories
from app.pipeline.llm import HOUSE_RULES, READER, Checker, ask


def _stories_block(stories: list[dict]) -> str:
    lines = ["<stories>"]
    for i, st in enumerate(stories, 1):
        lines.append(f"{i}. [{st.get('label', 'World')}] {st['title']}")
        if st.get("summary"):
            lines.append(f"   {st['summary']}")
        lines.append(f"   Carried by: {', '.join(link['name'] for link in st['links'])}")
    return "\n".join(lines + ["</stories>"])


def _facts_block(facts: list[dict]) -> str:
    return "\n".join(["<facts>", *(f"{f['id']} | {f['text']}" for f in facts), "</facts>"])


def _story_ref(st: dict) -> dict:
    return {"title": st["title"], "url": st["url"], "outlets": [link["name"] for link in st["links"]]}


# ---- one concept + bull and bear ---------------------------------------------

class Step(BaseModel):
    label: str
    detail: str


class ConceptOut(BaseModel):
    story: int
    title: str
    steps: list[Step]
    explain: str
    today: str
    remember: str


class Case(BaseModel):
    headline: str
    points: list[str]


class LeadOut(BaseModel):
    story: int
    question: str
    bull: Case
    bear: Case
    watch: str


class TeachOut(BaseModel):
    concept: ConceptOut
    lead: LeadOut


TEACH_SYSTEM = f"""You write the two teaching sections of a personal morning news brief.

{READER}

Section 1, "One concept": pick one durable idea from economics, markets, geopolitics or the AI industry that explains one of today's stories, and teach it so it sticks. Choose a mechanism the reader can reuse for years ("Why a strong dollar weakens the yen", "How export controls work", "What a yield curve tells you"), not a summary of the news.
- title: the concept as a short question or statement, at most 9 words.
- steps: 2 to 4 links of a cause-and-effect chain, in order. Each has a label (at most 5 words) and a detail (one sentence, at most 18 words).
- explain: the idea in plain words, at most 70 words. A smart reader new to the field should follow it.
- today: one sentence, at most 30 words, tying the concept to the story you picked.
- remember: the one-line rule of thumb to keep, at most 16 words.
- Do not repeat a concept from <already_taught>.

Section 2, "Bull and bear": take the single story that matters most to the reader's money and set out two honest readings of where it goes next.
- question: what is at stake, at most 12 words.
- bull and bear: each a headline (at most 7 words) and exactly 3 points (each at most 20 words). Bull is the reading where things go well for the asset or outcome in question; bear is where they go badly. Make both as strong as the material allows. Points are possibilities ("if customers hedge toward rivals, ..."), not predictions stated as fact.
- watch: one sentence starting "Watch whether", at most 26 words, naming the observable signal that would show which reading is winning.

{HOUSE_RULES}
- Refer to stories by their number in <stories>. Use a different story for each section when you can, so the reader learns two things. For bull and bear, prefer the story carried by the most outlets among those that touch the reader's money."""


def teach(data: dict, taught: list[str], llm: dict, http: httpx.Client | None = None) -> tuple[dict | None, dict]:
    stories = candidate_stories(data)
    facts = data.get("facts") or []
    if len(stories) < 2:
        return None, {"name": "teach", "note": "fewer than two stories today", "model": None, "tokens_in": 0, "tokens_out": 0}
    prompt = "\n\n".join([f"Today is {data.get('date_long', '')}.", _stories_block(stories), _facts_block(facts),
                          "<already_taught>\n" + ("\n".join(f"- {t}" for t in taught[-60:]) or "(nothing yet)") + "\n</already_taught>"])
    source = prompt

    def check(out: TeachOut) -> dict:
        c = Checker(source)
        co, le = out.concept, out.lead
        ok_c = c.index("concept.story", co.story, len(stories))
        ok_l = c.index("lead.story", le.story, len(stories))
        title = c.text("concept.title", co.title, 10)
        if title.lower().strip(" ?.") in {t.lower().strip(" ?.") for t in taught}:
            c.fail(f"the concept {title!r} was already taught; pick a different one")
        if not 2 <= len(co.steps) <= 4:
            c.fail(f"concept.steps needs 2 to 4 steps, not {len(co.steps)}")
        steps = [{"label": c.text("a step label", s.label, 6), "detail": c.text("a step detail", s.detail, 22)} for s in co.steps]
        concept = {"title": title, "steps": steps, "explain": c.text("concept.explain", co.explain, 80, 15),
                   "today": c.text("concept.today", co.today, 34), "remember": c.text("concept.remember", co.remember, 20)}
        cases = {}
        for side, case in (("bull", le.bull), ("bear", le.bear)):
            if len(case.points) != 3:
                c.fail(f"{side} needs exactly 3 points, not {len(case.points)}")
            cases[side] = {"headline": c.text(f"{side}.headline", case.headline, 9),
                           "points": [c.text(f"a {side} point", p, 24) for p in case.points]}
        watch = c.text("lead.watch", le.watch, 30)
        if not watch.lower().startswith("watch whether"):
            c.fail('lead.watch must start with "Watch whether"')
        question = c.text("lead.question", le.question, 14)
        c.raise_if_any()
        if ok_c:
            concept["story"] = _story_ref(stories[co.story - 1])
        lead = {"question": question, **cases, "watch": watch}
        if ok_l:
            lead["story"] = _story_ref(stories[le.story - 1])
        return {"concept": concept, "lead": lead}

    return ask("One concept and bull/bear", TEACH_SYSTEM, prompt, TeachOut, llm, tier="pro", check=check, http=http)


# ---- the editor: which region stories matter, and sorting AI news -------------

class CardVerdict(BaseModel):
    id: int
    market_moving: bool
    why: str


class AIItem(BaseModel):
    id: int
    bucket: Literal["models", "chips", "regulation", "jobs", "skip"]


class Situation(BaseModel):
    id: int
    situation: str


class EditorOut(BaseModel):
    cards: list[CardVerdict]
    ai: list[AIItem]
    five: list[Situation] = []


EDITOR_SYSTEM = f"""You are the desk editor of a personal morning news brief. Two sorting jobs and one line of writing.

{READER}

Job 1, <cards>: one candidate story per region. For each, decide whether it is market-moving: would it plausibly move prices, rates, currencies, trade, supply chains or a major company within weeks? Human-interest, crime, culture, sport and routine politics are not. Be strict; most days only a few qualify. For each card give:
- market_moving: true or false
- why: if true, one "why it matters" sentence for the reader's money or career, at most 22 words. If false, an empty string.

Job 2, <ai_items>: sort each AI and tech headline into one bucket:
- models: new models, products, research results, benchmarks, agents
- chips: chips, GPUs, data centers, the semiconductor supply chain, export controls
- regulation: laws, courts, regulators, safety policy, antitrust
- jobs: hiring, layoffs, pay, skills, the AI job market
- skip: not about AI or the tech industry, gadget reviews, opinion with no news, or a duplicate of an earlier item

Job 3, <five>: the day's top stories, each with what the outlets reported. For each, write
- situation: where things stand now and what comes next, at most 25 words, for a reader who has only seen the headline. Add what the headline leaves out (who, the current state, the next step or deadline) instead of repeating it. Use only what the reports say; if they don't say what comes next, just say where it stands. Plain words, no hedging filler.

Give a verdict for every id in all three lists.

{HOUSE_RULES}"""


def editor(cards: list[dict], ai_items: list[dict], llm: dict, http: httpx.Client | None = None,
           five: list[dict] | None = None) -> tuple[dict | None, dict]:
    five = five or []
    if not cards and not ai_items and not five:
        return {"cards": {}, "ai": {}, "five": {}}, {"name": "editor", "note": None, "model": None, "tokens_in": 0, "tokens_out": 0}
    lines = ["<cards>"]
    for i, card in enumerate(cards, 1):
        st = card["story"]
        lines.append(f"{i}. [{card['label']}] {st['title']}" + (f" — {st['summary']}" if st.get("summary") else ""))
    lines += ["</cards>", "", "<ai_items>"]
    lines += [f"{i}. {st['title']}" for i, st in enumerate(ai_items, 1)]
    lines += ["</ai_items>", "", "<five>"]
    for i, st in enumerate(five, 1):
        lines.append(f"{i}. {st['title']}")
        for r in st.get("reports") or [{"source": "", "title": st["title"], "text": st.get("summary", "")}]:
            lines.append(f"   - {r['source']}: {r['title']}" + (f" — {r['text']}" if r.get("text") else ""))
    lines.append("</five>")
    prompt = "\n".join(lines)

    def check(out: EditorOut) -> dict:
        c = Checker(prompt)
        verdicts, buckets, situations = {}, {}, {}
        for v in out.cards:
            if c.index("a card id", v.id, len(cards)) and v.market_moving:
                verdicts[v.id - 1] = c.text(f"card {v.id} why", v.why, 26)
        for a in out.ai:
            if c.index("an ai item id", a.id, len(ai_items)):
                buckets[a.id - 1] = a.bucket
        for f in out.five:
            if c.index("a five id", f.id, len(five)):
                situations[f.id - 1] = c.text(f"five {f.id} situation", f.situation, 27, min_words=6)
        c.raise_if_any()
        return {"cards": verdicts, "ai": buckets, "five": situations}

    return ask("Story sorting", EDITOR_SYSTEM, prompt, EditorOut, llm, tier="flash", check=check, http=http)


# ---- geopolitics: who wants what ---------------------------------------------

class Actor(BaseModel):
    name: str
    wants: str
    leverage: str
    red_line: str
    sources: list[int]


class ConflictOut(BaseModel):
    key: str
    status: str
    market_impact: Literal[1, 2, 3]
    actors: list[Actor]


class GeoOut(BaseModel):
    conflicts: list[ConflictOut]


NOT_REPORTED = "Not in recent coverage"
GEO_SYSTEM = f"""You maintain the "who wants what" grids in a personal morning news brief: one grid per conflict, the way an analyst lays out a negotiation.

{READER}

For each conflict in <conflicts> you get recent articles (numbered) and, when there is one, the grid from the last edition. Produce an updated grid:
- key: the conflict's key, copied exactly.
- status: where things stand today in one sentence, at most 24 words.
- market_impact: how much this conflict is moving markets right now: 3 = moving oil, currencies or stocks this week; 2 = a live risk traders are watching; 1 = little market effect at present.
- actors: 2 to 4 of the main parties. For each:
  - name: the state, group or bloc, at most 4 words.
  - wants: its main demand or goal, at most 16 words.
  - leverage: what it can use to get it, at most 16 words.
  - red_line: what it has said it will not accept, at most 16 words.
  - sources: the numbers of the articles that support this row.

Every cell must rest on the articles or on the previous grid. When the material does not say, write exactly "{NOT_REPORTED}" in that cell; never fill a gap from memory. Keep rows from the previous grid that still hold, and change a cell only when a newer article supersedes it. Describe each party's stated position in neutral terms and give each party the same care.

{HOUSE_RULES}"""


def geo(active: list[dict], llm: dict, http: httpx.Client | None = None) -> tuple[dict | None, dict]:
    """active: [{key, conflict, articles: [{title, text, source, url, day}], previous}]"""
    if not active:
        return {}, {"name": "geo", "note": None, "model": None, "tokens_in": 0, "tokens_out": 0}
    lines, index = ["<conflicts>"], {}
    n = 0
    for spec in active:
        lines.append(f'<conflict key="{spec["key"]}" name="{spec["conflict"]}">')
        for art in spec["articles"]:
            n += 1
            index[n] = (spec["key"], art)
            lines.append(f"{n}. ({art['source']}, {art['day']}) {art['title']}" + (f" — {art['text']}" if art.get("text") else ""))
        if spec.get("previous"):
            lines.append("Previous grid: status: " + spec["previous"].get("status", ""))
            for a in spec["previous"].get("actors", []):
                lines.append(f"  {a['name']} | wants: {a['wants']} | leverage: {a['leverage']} | red line: {a['red_line']}")
        lines.append("</conflict>")
    lines.append("</conflicts>")
    prompt = "\n".join(lines)
    keys = {spec["key"]: spec for spec in active}

    def check(out: GeoOut) -> dict:
        c = Checker(prompt)
        result = {}
        for conf in out.conflicts:
            if conf.key not in keys:
                c.fail(f"conflict key {conf.key!r} is not one of {sorted(keys)}")
                continue
            if not 2 <= len(conf.actors) <= 4:
                c.fail(f"{conf.key} needs 2 to 4 actors, not {len(conf.actors)}")
            previous = {a["name"]: a for a in (keys[conf.key].get("previous") or {}).get("actors", [])}
            actors = []
            for a in conf.actors:
                links = []
                for s in a.sources:
                    if s not in index or index[s][0] != conf.key:
                        c.fail(f"{conf.key}: source {s} is not one of this conflict's articles")
                    else:
                        art = index[s][1]
                        links.append({"name": art["source"], "url": art["url"]})
                if not links and a.name in previous:
                    links = previous[a.name].get("links", [])  # a row carried over keeps its earlier sources
                if not links:
                    c.fail(f"{conf.key}: the row for {a.name} cites no article")
                seen, unique = set(), []
                for link in links:
                    if link["url"] not in seen:
                        seen.add(link["url"])
                        unique.append(link)
                actors.append({"name": c.text("an actor name", a.name, 5), "wants": c.text(f"{a.name} wants", a.wants, 20),
                               "leverage": c.text(f"{a.name} leverage", a.leverage, 20),
                               "red_line": c.text(f"{a.name} red line", a.red_line, 20), "links": unique[:3]})
            result[conf.key] = {"status": c.text(f"{conf.key} status", conf.status, 28),
                                "market_impact": conf.market_impact, "actors": actors}
        missing = set(keys) - set(result)
        if missing and not c.errors:
            c.fail(f"no grid for {sorted(missing)}")
        c.raise_if_any()
        return result

    return ask("Who wants what", GEO_SYSTEM, prompt, GeoOut, llm, tier="pro", check=check, http=http)


# ---- Sunday: the week in review ------------------------------------------------

class WeekItem(BaseModel):
    story: int
    headline: str
    line: str


class DeepDive(BaseModel):
    story: int
    title: str
    paragraphs: list[str]
    takeaway: str


class WeeklyOut(BaseModel):
    week: list[WeekItem]
    deep_dive: DeepDive
    long_read: int
    long_read_why: str


WEEKLY_SYSTEM = f"""You write the Sunday "week in review" edition of a personal morning news brief.

{READER}

From <stories> (the week's main stories, numbered, with the days they ran) and <facts>:
- week: the 5 developments that mattered most this week for markets, geopolitics and AI, most important first. Merge stories about the same event and pick one number to stand for it. Each has a headline (at most 5 words) and a line (one sentence, at most 28 words) saying what changed over the week.
- deep_dive: one story worth understanding properly. title (at most 10 words), then 3 or 4 paragraphs (each at most 75 words): what happened, how it works or why it happened, who is affected, and what to watch next. takeaway: the lesson to keep, at most 24 words.
- long_read: the number of the one item in <long_reads> most worth an hour of the reader's Sunday, given this week's news. long_read_why: one sentence, at most 26 words, on why it fits this week.

{HOUSE_RULES}"""


def weekly(stories: list[dict], facts: list[dict], long_reads: list[dict], date_long: str, llm: dict,
           http: httpx.Client | None = None) -> tuple[dict | None, dict]:
    if len(stories) < 3:
        return None, {"name": "weekly", "note": "fewer than three stories this week", "model": None, "tokens_in": 0, "tokens_out": 0}
    lines = [f"Today is {date_long}.", "", "<stories>"]
    for i, st in enumerate(stories, 1):
        lines.append(f"{i}. ({st['days']}) {st['title']}")
        lines += [f"   {t}" for t in st.get("texts", [])[:3]]
    lines += ["</stories>", "", _facts_block(facts), "", "<long_reads>"]
    lines += [f"{i}. {lr['source']}: {lr['title']}" + (f" — {lr['text']}" if lr.get("text") else "") for i, lr in enumerate(long_reads, 1)]
    lines.append("</long_reads>" if long_reads else "(none available this week; answer 0)\n</long_reads>")
    prompt = "\n".join(lines)

    def check(out: WeeklyOut) -> dict:
        c = Checker(prompt)
        if not 3 <= len(out.week) <= 5:
            c.fail(f"week needs 3 to 5 items, not {len(out.week)}")
        week = []
        for item in out.week:
            if c.index("a week item's story", item.story, len(stories)):
                week.append({"headline": c.text("a week headline", item.headline, 7), "line": c.text("a week line", item.line, 32),
                             "story": {"title": stories[item.story - 1]["title"], "url": stories[item.story - 1]["url"]}})
        dd = out.deep_dive
        if not 3 <= len(dd.paragraphs) <= 4:
            c.fail(f"deep_dive needs 3 or 4 paragraphs, not {len(dd.paragraphs)}")
        deep = {"title": c.text("deep_dive.title", dd.title, 12),
                "paragraphs": [c.text("a deep-dive paragraph", p, 85, 12) for p in dd.paragraphs],
                "takeaway": c.text("deep_dive.takeaway", dd.takeaway, 28)}
        if c.index("deep_dive.story", dd.story, len(stories)):
            st = stories[dd.story - 1]
            deep["story"] = {"title": st["title"], "url": st["url"], "links": st.get("links", [])}
        read = None
        if long_reads:
            if c.index("long_read", out.long_read, len(long_reads)):
                read = {**long_reads[out.long_read - 1], "why": c.text("long_read_why", out.long_read_why, 30)}
        c.raise_if_any()
        return {"week": week, "deep_dive": deep, "long_read": read}

    return ask("Week in review", WEEKLY_SYSTEM, prompt, WeeklyOut, llm, tier="pro", check=check, http=http)
