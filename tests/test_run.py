"""End-to-end: fixtures in, edition out, no network."""
import json
import re
from datetime import date, datetime

from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, select

from app.models import Article, Edition, Event, MarketPoint, Story
from app.pipeline.flow import FlowChannel, FlowEvent, FlowPath, FlowPlan
from app.pipeline.render import render_edition
from app.pipeline.run import run, window
from app.settings import tz
from tests.test_flow import FakeLLM, reply

NOW = datetime(2026, 11, 12, 6, 30, tzinfo=tz())  # Thursday 6:30 ET
DAY = date(2026, 11, 12)


def test_window_monday_reaches_back_to_friday():
    start, end = window(datetime(2026, 11, 16, 6, 30, tzinfo=tz()))
    assert start.strftime("%a %H:%M") == "Fri 06:30"
    start, _ = window(NOW)
    assert start.strftime("%a %H:%M") == "Wed 06:30"


def _engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'test.db'}")


def _run(tmp_path, client, eng):
    return run(DAY, client=client, now_local=NOW, eng=eng, out_dir=tmp_path)


def test_missing_sources_are_named_and_the_edition_still_publishes(tmp_path, client):
    ed = _run(tmp_path, client, _engine(tmp_path))
    assert ed.status == "partial"
    joined = " | ".join(ed.warnings)
    assert "NYT_API_KEY" in joined
    assert "NPR feed failed" in joined and "The Economic Times feed failed" in joined
    assert "Market data failed" not in joined
    assert "Partial edition" in ed.html
    # no DeepSeek key: the big picture says why it isn't drawn
    assert "Big picture off: add DEEPSEEK_API_KEY" in joined
    assert "Not drawn today. Big picture off" in ed.html


def _story_number(prompt: str, headline_start: str) -> int:
    return int(re.search(rf"^(\d+)\. \[[^\]]*\] {re.escape(headline_start)}", prompt, re.M | re.I).group(1))


def test_big_picture_is_drawn_from_claudes_plan(tmp_path, client):
    def answer(prompt):  # a stand-in for Claude that reads story numbers off the prompt
        rate, chips = _story_number(prompt, "Central bank"), _story_number(prompt, "Chipmaker shares slide")
        return reply(FlowPlan(
            events=[FlowEvent(story=chips, label="Chip export curbs", detail="Licensing widens", tone="bad"),
                    FlowEvent(story=rate, label="Rates on hold", detail="Inflation cools", tone="progress")],
            channels=[FlowChannel(id="chips", label="Chip stocks", fact="IXIC"),
                      FlowChannel(id="rates", label="Rate path", fact="FED")],
            paths=[FlowPath(story=chips, channel="chips", lands="tech", weight=3,
                            why="Tighter licences cut chipmakers' sales abroad, which weighs on their shares."),
                   FlowPath(story=chips, channel="chips", lands="goods", weight=1,
                            why="Fewer chips shipped means slower supply and dearer electronics down the line."),
                   FlowPath(story=rate, channel="rates", lands="loans", weight=2,
                            why="Cooling inflation lets the Fed hold, so borrowing costs stop climbing.")]))

    ed = run(DAY, client=client, now_local=NOW, eng=_engine(tmp_path), out_dir=tmp_path, llm=FakeLLM(answer))
    flow = ed.json_["flow"]
    assert [e["label"] for e in flow["events"]] == ["Chip export curbs", "Rates on hold"]
    assert flow["channels"][1]["sub"] == "Fed 3.75–4.00% · next Dec 9"
    assert "Two stories, and where they land for you" in ed.html
    assert "viewBox=\"0 0 1000" in ed.html  # the flow diagram is drawn
    assert "How it moves" in ed.html and "dearer electronics" in ed.html
    assert 'class="card c-down"' in ed.html and 'class="card c-up"' in ed.html  # tones color the five
    assert not any("Big picture" in w for w in ed.warnings)
    assert any("claude-opus-5-5 chose the stories" in n for n in ed.json_["notes"])
    assert render_edition(ed.json_) == ed.html


def test_full_edition(tmp_path, client, monkeypatch):
    monkeypatch.setenv("NYT_API_KEY", "test-nyt")
    eng = _engine(tmp_path)
    ed = _run(tmp_path, client, eng)
    e = ed.json_

    # stories: the rate story is carried by three outlets, so it leads the five
    assert e["five"][0]["outlets"] == ["bbc", "guardian", "nyt"]
    assert e["five"][0]["label"] == "Economy"
    assert "Ceasefire talks resume in Geneva" in [s["title"] for s in e["five"]]
    assert e["number"] == 1

    # markets: every index uses the same fixture, so one day and no weekday labels
    m = e["markets"]
    assert [b["label"] for b in m["bars"]] == ["Nasdaq", "S&P 500", "Dow", "Nikkei"]
    assert all(b["change_pct"] == 1.0 for b in m["bars"])
    assert m["headline"] == "Wednesday was green."
    assert e["trend"]["points"][-1] == {"date": "2026-11-11", "close": 7595.2}

    # rates: computed from the series, next meetings from config/calendar.yaml
    rates = {r["name"]: r for r in e["rates"]}
    assert rates["US Fed"]["rate"] == "3.75–4.00%"
    assert rates["US Fed"]["move"] == {"dir": "hike", "date": "Sep 17", "size": "0.25 pt"}
    assert rates["US Fed"]["next"] == {"date": "Dec 9", "in": "in 27 days"}
    assert rates["Bank of Canada"]["move"]["date"] == "Oct 29"
    assert rates["ECB (deposit rate)"]["move"] is None
    assert rates["ECB (deposit rate)"]["move_note"] == "No change since Oct 1"
    assert rates["Bank of Japan"]["rate"] == "—"

    # agenda: the next four weeks, then a "later" line
    assert [r["title"] for r in e["agenda"]["rows"]] == [
        "Fed rate decision", "Bank of Canada rate decision", "US inflation for November"]
    assert e["agenda"]["later"][0] == "ECB rate decision (Dec 17)"

    # the teaching-edition sections that need no model
    assert [p["label"] for p in e["sparks"]["panels"]][:2] == ["S&P 500", "Nasdaq"]
    rp = e["ratepath"]
    assert rp["headline"].startswith("The Fed is raising rates")
    assert rp["next"] == {"date": "2026-12-09", "label": "Fed decides Dec 9"}
    assert [s["name"] for s in rp["series"]] == ["US Fed", "Bank of Canada", "ECB (deposit rate)"]
    assert e["ai"]["hiring"]["text"].startswith("180 of 400 posts") and "up from 40% in October" in e["ai"]["hiring"]["text"]
    assert [r["ticker"] for r in e["watchlist"]["rows"]] == ["NVDA", "GOOGL", "META", "AMZN", "AMPX"]
    assert e["watchlist"]["priced"] == 0 and "MARKET_DATA_API_KEY" in e["watchlist"]["note"]
    assert e["calls"]["open"] == [] and e["mode"] == "daily"   # Nov 12 is a Thursday: no new questions
    assert "Not written today" in " ".join(ed.warnings)         # no DeepSeek key in tests

    for section in ("Today in", "one month, not one day", "where we are in the cycle", "where risk lives",
                    "AI and your field", "Coming up", "Built from"):
        assert section in ed.html
    assert ed.html.count("<svg") >= 7  # 5 small trend charts, the rate path and the map
    assert (tmp_path / "2026-11-12.html").exists()
    assert json.loads((tmp_path / "2026-11-12.json").read_text())["date"] == "2026-11-12"

    # re-running the same day replaces rather than duplicates
    with Session(eng) as s:
        counts = (len(s.exec(select(Story)).all()), len(s.exec(select(MarketPoint)).all()),
                  len(s.exec(select(Event)).all()))
    _run(tmp_path, client, eng)
    with Session(eng) as s:
        assert len(s.exec(select(Story)).all()) == counts[0]
        assert len(s.exec(select(MarketPoint)).all()) == counts[1]
        assert len(s.exec(select(Event)).all()) == counts[2]
        assert len(s.exec(select(Article)).all()) == 5
        assert len(s.exec(select(Edition)).all()) == 1


def test_scheduler_skips_early_runs_and_complete_editions(tmp_path, client):
    from app.pipeline.run import skip_reason
    eng = _engine(tmp_path)
    assert "before 4 a.m." in skip_reason(datetime(2026, 11, 12, 3, 30, tzinfo=tz()), eng)
    assert skip_reason(datetime(2026, 11, 12, 4, 7, tzinfo=tz()), eng) is None
    assert skip_reason(NOW, eng) is None                        # nothing built yet
    with Session(eng) as s:
        s.add(Edition(date=DAY, number=1, status="partial"))
        s.commit()
    assert skip_reason(NOW, eng) is None                        # a partial edition is retried
    with Session(eng) as s:
        s.get(Edition, DAY).status = "published"
        s.commit()
    assert "already complete" in skip_reason(NOW, eng)


def test_stored_edition_re_renders_identically(tmp_path, client):
    ed = _run(tmp_path, client, _engine(tmp_path))
    assert render_edition(ed.json_) == ed.html


def test_server_serves_latest(tmp_path, client, monkeypatch):
    eng = _engine(tmp_path)
    _run(tmp_path, client, eng)
    import app.db as db
    import app.main as main
    monkeypatch.setattr(db, "_engine", eng)
    monkeypatch.setattr(main, "engine", lambda: eng)
    with TestClient(main.app) as tc:
        assert "The Morning Brief" in tc.get("/").text
        assert tc.get("/edition/2026-11-12").status_code == 200
        assert tc.get("/edition/2026-11-11").status_code == 404
        assert tc.get("/api/editions").json()[0]["date"] == "2026-11-12"
        assert tc.get("/api/edition/2026-11-12").json()["number"] == 1
        assert "2026-11-12" in tc.get("/archive").text
