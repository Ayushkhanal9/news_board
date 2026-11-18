# Morning Brief

Local-first app that gathers the day's news and publishes a morning brief by
7:00 a.m. ET. Spec: the build handoff (Nov 12, 2026); visual reference:
`reference/2026-11-12 Morning Brief.html`.

**Status: the teaching edition.** Each daily brief reports, teaches and tracks:

| Section | Built from |
|---|---|
| Today in five | top stories by outlet coverage and the reader's topics (code) |
| The big picture | flow diagram: DeepSeek Pro picks stories, channels and weights; figures come from dated facts |
| Your watchlist | NVDA, GOOGL, META, AMZN, AMPX: Alpha Vantage closes (free key) and the stories that name each company |
| Bull and bear | DeepSeek Pro: two readings of the biggest story and the signal that settles it |
| One concept | DeepSeek Pro: one reusable idea a day, never repeated; all of them collect at `/concepts` |
| Markets | five one-month trend lines (S&P 500, Nasdaq, Brent, yen, 10-yr yield) from FRED |
| The rate path | two years of Fed, Bank of Canada and ECB rates, the next decision, and the 2-yr yield as the market's read |
| Geopolitics | hotspot map sized by market impact, plus a "who wants what" grid per active conflict, written only from gathered articles and kept as a standing dossier |
| AI and your field | TechCrunch, The Verge, Guardian AI and MIT Tech Review, sorted by DeepSeek Flash into models, chips, regulation and jobs; AI hiring pulse from Hacker News's monthly hiring thread |
| Around the world | region cards only when DeepSeek Flash judges the story market-moving, each with a "why it matters" line |
| Coming up | `config/calendar.yaml`: rate decisions and CPI releases from official calendars |
| Your calls | prediction log: three yes/no questions each Friday, answered on the page, settled later from data |

**Sunday** is the week in review: the week in five, one deep dive, one long read
(Foreign Affairs, Stratechery or SemiAnalysis) and the week's concepts. Preview
it any day with `uv run python -m app.pipeline.run --mode weekly` (this replaces
that day's edition).

Every written section goes through `app/pipeline/llm.py`: the model answers in a
schema, code checks ids, lengths and that no number appears unless the sources
give it, and a failed answer is retried once. If a section still fails it is left
out and named in the banner; the edition always publishes. A daily edition makes
four DeepSeek calls in parallel (about 35,000 tokens, 90 seconds).

Not built yet: story-of-the-day chart, confidence labels from claim-level
fact-checking, real futures pricing for the rate path, a Bank of Japan rate source.

### The big picture (DeepSeek)

`app/pipeline/flow.py` asks a model once per edition for a structured plan. By
default that's **DeepSeek V4 Pro** (`deepseek-v4-pro`, JSON mode), with the key
read from `DEEPSEEK_API_KEY` in `~/Documents/Repos/.env` (`llm:` in
`config.yaml`). Use `deepseek_model: deepseek-flash` for a cheaper, lighter run.
Two Claude backends remain as options: `backend: cli` runs `claude -p` on a
Claude subscription, `backend: api` uses an Anthropic API key.

The model gets the day's top stories, a list of dated facts (index moves, Brent,
yields, the dollar, policy rates) by id, and the fixed destinations. It returns
stories, channels, destinations and weights only. Code then enforces the rules:

- 2–4 stories, each from the list; every story has a path; at most 5 channels and 5 destinations
- fact and destination ids must exist; labels stay within length limits
- no number may appear unless the story or a fact gives it (figures are printed from the facts)

A plan that fails is sent back once with the failures listed; a second failure,
a refusal, a usage limit or a missing login leaves the section marked "Not drawn
today" with the reason, and the rest of the edition publishes.

## Run it

```
make setup      # uv sync, create .env and the SQLite db
make cloud      # build today's edition on GitHub now (needs the gh CLI)
make serve      # http://localhost:8000  (/, /edition/{date}, /archive, /concepts, /api/*)
make test       # offline fixture tests
make schedule   # install the Mac job that pulls new editions every 30 minutes
make logs       # the latest GitHub runs and the Mac's pulls
make brief      # build on this Mac instead (testing only, see below)
```

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 itself). If `uv`
isn't on your PATH, the Makefile falls back to `~/Library/Python/3.9/bin/uv`.

Keys go in `.env`. `NYT_API_KEY` (developer.nytimes.com) adds NYT Top Stories; `MARKET_DATA_API_KEY` (free at alphavantage.co) adds watchlist prices;
the big picture reads `DEEPSEEK_API_KEY` from `~/Documents/Repos/.env`; `ANTHROPIC_API_KEY` is only for `llm.backend: api`. Without
them the edition still publishes from RSS, with a "Partial edition" banner
naming what's missing. Market and rate data need no key.

`config/calendar.yaml` holds dated events (rate decisions, CPI releases). Add
next year's dates when the banks and agencies publish them.

## Where it runs

The brief is built by GitHub Actions (`.github/workflows/brief.yml`), so the Mac
can be asleep or off. The workflow has seven off-peak slots between 10:07 and 12:13
UTC (GitHub delays or drops scheduled runs when busy, most on the hour and half
hour), so the first one after 6 a.m. ET builds the edition. With `--scheduled`
the rest stop in seconds, or retry if the edition came out partial.
Each run commits `editions/` and `data/brief.db` back to the repo, so the
concepts, dossiers and prediction log carry over from day to day.

Keys are repository secrets (Settings → Secrets and variables → Actions):
`DEEPSEEK_API_KEY`, `NYT_API_KEY`, and optionally `MARKET_DATA_API_KEY`.

The Mac only pulls (`make schedule`); `make serve` then shows the newest edition.
Avoid `make brief` on the Mac except to test: it changes the local database,
and the next pull will refuse to overwrite it (`git checkout data/brief.db` fixes that).

## Layout

```
app/
  main.py               FastAPI server
  models.py             SQLModel tables (source, article, story, claim, market_point, event, edition)
  pipeline/
    gather/             nyt_api.py, rss.py, markets.py (FRED CSV, Bank of Canada Valet)
    tagging.py          keyword tags: regions, topics, places, sports skip-list
    cluster.py          rare-word headline clustering + placeholder impact score
    assemble.py         edition JSON from the database (five, cards, markets, rates, facts, agenda)
    llm.py              one checked-JSON path to DeepSeek (pro and flash tiers)
    editorial.py        concept, bull/bear, story sorting, who-wants-what, week in review
    sections.py         trend lines, rate path, watchlist, AI section, hotspots, Sunday inputs
    predictions.py      the prediction log: ask on Fridays, settle from data
    flow.py             the big picture: DeepSeek (or Claude) call, code-enforced checks, one retry
    visuals/            sankey.py, spark.py, ratepath.py, worldmap.py (+ bars.py, line.py): SVG in the reference style, from stored rows only
    render.py           edition JSON -> HTML (Jinja2)
    run.py              orchestrates one edition
  templates/            brief.html, archive.html, base.css (ported from the reference)
config/config.yaml      regions, topics, tags, watchlist, sources + tiers, market series
config/calendar.yaml    scheduled events from official calendars
ops/                    launchd plist template
tests/                  offline fixture tests (synthetic fixtures, no outlet text)
```
