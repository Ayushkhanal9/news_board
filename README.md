# Morning Brief

Local-first app that gathers the day's news and publishes a morning brief by
7:00 a.m. ET. Spec: the build handoff (Nov 12, 2026); visual reference:
`reference/2026-11-12 Morning Brief.html`.

**Status: week 1.** Fetchers for NYT Top Stories, five outlet RSS feeds and
daily index closes (FRED); naive title clustering; a plain top-10 page; launchd
job. No LLM, claims or verification yet, so stories carry no confidence label.

## Run it

```
make setup      # uv sync, create .env and the SQLite db
make brief      # run one edition now -> editions/YYYY-MM-DD.html
make serve      # http://localhost:8000  (/, /edition/{date}, /archive, /api/editions, /api/edition/{date})
make test       # offline fixture tests
make schedule   # install the launchd job for 6:30 a.m.
make logs       # tail logs/brief.log
```

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 itself). If `uv`
isn't on your PATH, the Makefile falls back to `~/Library/Python/3.9/bin/uv`.

Keys go in `.env`: `NYT_API_KEY` (developer.nytimes.com) and `FRED_API_KEY`
(fred.stlouisfed.org). Without them the edition still publishes from RSS, with a
"Partial edition" banner naming what's missing.

## Scheduling notes

- launchd uses the Mac's local time zone; 06:30 is ET only while the Mac is on Eastern time.
- A job missed while the Mac sleeps runs when it wakes. To build before you're up:
  `sudo pmset repeat wakeorpoweron MTWRFSU 06:25:00`, and keep the Mac on power.

## Layout

```
app/
  main.py               FastAPI server
  models.py             SQLModel tables (source, article, story, claim, market_point, event, edition)
  pipeline/
    gather/             nyt_api.py, rss.py, markets.py
    cluster.py          title-overlap clustering + placeholder impact score
    render.py           edition JSON -> HTML (Jinja2)
    run.py              orchestrates one edition
  templates/            brief.html, archive.html, base.css
config/config.yaml      regions, topics, watchlist, sources + tiers
ops/                    launchd plist template
tests/                  offline fixture tests (synthetic fixtures, no outlet text)
```
