"""The teaching edition: prediction log, written sections' checks, new charts,
watchlist prices and the Sunday layout. No network; DeepSeek is a mock transport."""
import json
from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlmodel import Session, create_engine

from app.db import init_db
from app.models import Event, MarketPoint, Prediction, Source, SourceKind
from app.pipeline import editorial, predictions
from app.pipeline.gather.markets import parse_alphavantage_daily
from app.pipeline.llm import bad_numbers
from app.pipeline.run import run
from app.pipeline.visuals.ratepath import rate_path
from app.pipeline.visuals.spark import spark
from app.pipeline.visuals.worldmap import world_map
from app.settings import config, tz
from tests.conftest import fixture

CFG = config()
LLM = CFG["llm"]
FRI = date(2026, 11, 13)


# ---- prediction log -----------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    init_db(eng)
    with Session(eng) as s:
        for sid in ("fred", "fed"):
            s.add(Source(id=sid, name=sid, kind=SourceKind.primary))
        for d, v in ((date(2026, 11, 11), 7500.0), (date(2026, 11, 12), 7600.0)):
            s.add(MarketPoint(symbol="SPX", date=d, close=v, source_id="fred"))
        for d, v in ((date(2026, 9, 16), 3.75), (date(2026, 9, 17), 4.0), (date(2026, 11, 12), 4.0)):
            s.add(MarketPoint(symbol="FED_HI", date=d, close=v, source_id="fred"))
        s.add(Event(date=date(2026, 12, 9), title="Fed rate decision", category="rates", source_id="fed"))
        s.commit()
        yield s


def test_questions_are_asked_once_on_fridays_only(db):
    assert predictions.generate(db, CFG, date(2026, 11, 12)) == 0      # Thursday
    assert predictions.generate(db, CFG, FRI) == 2                     # Fed decision + S&P (no Brent or Nasdaq data here)
    assert predictions.generate(db, CFG, FRI) == 0                     # not twice
    qs = [q["question"] for q in predictions.snapshot(db, FRI)["open"]]
    assert "Will the S&P 500 close higher on Fri Nov 20 than its last close (7,600.00 on Nov 12)?" in qs
    assert "Will the Fed raise its policy rate at the Dec 9 decision?" in qs


def test_calls_are_settled_from_data_and_scored(db):
    predictions.generate(db, CFG, FRI)
    level, rate = sorted(predictions.snapshot(db, FRI)["open"], key=lambda q: q["settles"] != "Fri Nov 20")
    assert predictions.answer(db, level["id"], "yes", FRI) is not None
    assert predictions.answer(db, level["id"], "maybe", FRI) is None
    assert predictions.resolve(db, date(2026, 11, 20)) == 0             # that day's close isn't in yet
    db.add(MarketPoint(symbol="SPX", date=date(2026, 11, 20), close=7450.0, source_id="fred"))
    db.add(MarketPoint(symbol="FED_HI", date=date(2026, 12, 10), close=4.25, source_id="fred"))
    db.commit()
    assert predictions.resolve(db, date(2026, 12, 11)) == 2
    snap = predictions.snapshot(db, date(2026, 12, 11))
    by_q = {q["question"][:12]: q for q in snap["resolved"]}
    assert by_q["Will the S&P"]["outcome"] == "no" and by_q["Will the S&P"]["correct"] is False
    assert by_q["Will the Fed"]["outcome"] == "yes" and by_q["Will the Fed"]["correct"] is None  # never answered
    assert snap["score"] == {"correct": 0, "answered": 1, "missed": 1}
    assert predictions.answer(db, rate["id"], "yes", date(2026, 12, 11)) is None   # closed


def test_answers_go_to_a_file_and_reach_the_database_at_the_next_build(db, tmp_path):
    predictions.generate(db, CFG, FRI)
    q = predictions.snapshot(db, FRI)["open"][0]
    f = tmp_path / "answers.json"
    assert predictions.record_answer(db, q["id"], "yes", FRI, f)
    assert not predictions.record_answer(db, q["id"], "maybe", FRI, f)
    assert json.loads(f.read_text())[str(q["id"])]["call"] == "yes"
    assert db.get(Prediction, q["id"]).my_call is None                     # the database is untouched...
    assert predictions.snapshot(db, FRI, predictions.load_answers(f))["open"][0]["call"] == "yes"   # ...but the page shows it
    assert predictions.apply_answers(db, f) == 1 and db.get(Prediction, q["id"]).my_call == "yes"
    assert predictions.apply_answers(db, f) == 0                               # applying twice changes nothing


# ---- written sections: the checks ------------------------------------------------

def deepseek(*contents):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model": seen[-1]["model"], "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                                         "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(contents[len(seen) - 1])}}]})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.seen = seen
    return client


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr("app.pipeline.flow.deepseek_key", lambda llm: "sk-test")


def story(n, title, summary=""):
    return {"title": title, "url": f"https://x/{n}", "summary": summary, "label": "World", "topics": ["markets"],
            "links": [{"name": "BBC News", "url": f"https://x/{n}"}], "outlets": ["bbc"]}


DATA = {"date_long": "Friday, November 13, 2026", "regions": [], "stories": [],
        "five": [story(1, "Nvidia CEO Huang resigns", "Shares fell."), story(2, "Dollar hits a high as yen slides", "The yen neared 160.")],
        "facts": [{"id": "USDJPY", "text": "Yen per dollar: 158.23 (Fri Nov 6)"}]}


def teach_answer(**over):
    concept = {"story": 2, "title": "Why a strong dollar weakens the yen",
               "steps": [{"label": "US rates rise", "detail": "Higher yields pull money into dollars."},
                         {"label": "Yen is sold", "detail": "Investors swap yen for dollars to earn more."}],
               "explain": "Money flows to where it earns the most. When US rates sit above Japanese rates, investors sell yen and buy dollars, which pushes the yen down.",
               "today": "The yen neared 160 as the dollar hit a high.", "remember": "Follow the rate gap to read a currency."}
    lead = {"story": 1, "question": "What happens to Nvidia after Huang?",
            "bull": {"headline": "A steady handover", "points": ["If the new chief keeps customers, sales hold.", "If earnings beat, shares recover.", "If engineers stay, the roadmap holds."]},
            "bear": {"headline": "Customers start to hedge", "points": ["If buyers shift orders to rivals, growth slows.", "If talent leaves, products slip.", "If the probe widens, the stock stays under pressure."]},
            "watch": "Watch whether the first earnings call keeps its data-center outlook."}
    concept.update(over.get("concept", {})); lead.update(over.get("lead", {}))
    return {"concept": concept, "lead": lead}


def test_teach_resolves_stories_and_uses_pro(key):
    http = deepseek(teach_answer())
    out, meta = editorial.teach(DATA, [], LLM, http)
    assert meta["note"] is None and http.seen[0]["model"] == "deepseek-v4-pro"
    assert out["concept"]["story"]["title"] == "Dollar hits a high as yen slides"
    assert out["lead"]["story"]["url"] == "https://x/1" and len(out["lead"]["bull"]["points"]) == 3


def test_teach_rejects_invented_numbers_and_repeats_then_retries(key):
    bad = teach_answer(concept={"today": "The yen fell 12% this year."})
    http = deepseek(bad, teach_answer())
    out, meta = editorial.teach(DATA, [], LLM, http)
    assert out is not None and "the number 12" in http.seen[1]["messages"][1]["content"]
    out, meta = editorial.teach(DATA, ["Why a strong dollar weakens the yen"], LLM, deepseek(teach_answer(), teach_answer()))
    assert out is None and "already taught" in meta["note"]


def test_editor_keeps_only_market_moving_cards_and_uses_flash(key):
    cards = [{"label": "Europe", "story": story(1, "Spain strike over housing")}, {"label": "China", "story": story(2, "China widens export curbs")}]
    http = deepseek({"cards": [{"id": 1, "market_moving": False, "why": ""}, {"id": 2, "market_moving": True, "why": "Export curbs hit chip supply chains."}],
                     "ai": [{"id": 1, "bucket": "chips"}]})
    out, _ = editorial.editor(cards, [story(3, "New GPU export rule")], LLM, http)
    assert http.seen[0]["model"] == "deepseek-flash"
    assert out == {"cards": {1: "Export curbs hit chip supply chains."}, "ai": {0: "chips"}, "five": {}}


def test_editor_writes_a_checked_situation_line_for_the_five(key):
    five = [{**story(1, "Ukraine talks resume in Geneva"),
             "reports": [{"source": "BBC News", "title": "Ukraine talks resume in Geneva",
                          "text": "Envoys meet Monday. Kyiv rejects ceding territory."}]}]
    good = "Envoys meet Monday; Kyiv still rejects ceding territory, so a deal before the next round looks unlikely."
    invented = {"cards": [], "ai": [], "five": [{"id": 1, "situation": "Envoys meet Monday after 40 days of fighting and 3 failed rounds."}]}
    http = deepseek(invented, {"cards": [], "ai": [], "five": [{"id": 1, "situation": good}]})
    out, meta = editorial.editor([], [], LLM, http, five=five)
    prompt = http.seen[0]["messages"][1]["content"]
    assert "<five>" in prompt and "BBC News: Ukraine talks resume in Geneva — Envoys meet Monday" in prompt
    assert "the number 40" in http.seen[1]["messages"][1]["content"]        # invented figures are sent back
    assert out["five"] == {0: good} and meta["note"] is None


def test_geo_rows_must_cite_this_conflicts_articles(key):
    active = [{"key": "hormuz", "conflict": "Iran and the Gulf", "previous": None,
               "articles": [{"title": "Iran offers to reopen Hormuz", "text": "", "source": "BBC News", "url": "https://x/a", "day": "Nov 12"}]}]
    row = {"name": "Iran", "wants": "The blockade lifted.", "leverage": "Control of Hormuz.", "red_line": "Not in recent coverage", "sources": [1]}
    us = {**row, "name": "United States", "wants": "The nuclear program ended.", "sources": [7]}
    good = {"conflicts": [{"key": "hormuz", "status": "Talks continue.", "market_impact": 3, "actors": [row, {**us, "sources": [1]}]}]}
    bad = {"conflicts": [{**good["conflicts"][0], "actors": [row, us]}]}
    http = deepseek(bad, good)
    out, _ = editorial.geo(active, LLM, http)
    assert "source 7 is not one of this conflict" in http.seen[1]["messages"][1]["content"]
    assert out["hormuz"]["market_impact"] == 3 and out["hormuz"]["actors"][0]["links"] == [{"name": "BBC News", "url": "https://x/a"}]


def test_bad_numbers():
    assert bad_numbers("Brent at $92.14, up 3%", "Brent oil: $92.14") == ["3"]


# ---- data and charts -------------------------------------------------------------

def test_alphavantage_parse_and_quota_message():
    rows = parse_alphavantage_daily(json.loads(fixture("alphavantage_NVDA.json")))
    assert rows[-1] == (date(2026, 11, 11), 102.0) and rows == sorted(rows)
    with pytest.raises(ValueError, match="25 requests"):
        parse_alphavantage_daily({"Information": "rate limit is 25 requests per day"})


def test_spark_and_rate_path_and_map_draw_only_what_they_are_given():
    pts = [{"date": f"2026-11-{d:02d}", "close": 100 + d} for d in (2, 3, 4, 5, 6)]
    assert spark(pts, "S&P 500").count(",") >= 5 and spark(pts[:1]) == ""
    svg = rate_path({"start": "2024-11-13", "today": "2026-11-13", "end": "2027-01-27",
                     "series": [{"name": "US Fed", "label": "Fed 3.75–4.00%", "main": True, "steps": [["2024-11-13", 4.75], ["2026-09-17", 4.0]]},
                                {"name": "ECB", "label": "ECB 2.50%", "main": False, "steps": [["2024-11-13", 2.5]]},
                                {"name": "BoC", "label": "BoC 2.50%", "main": False, "steps": [["2024-11-13", 2.5]]}],
                     "next": {"date": "2026-12-09", "label": "Fed decides Dec 9"}, "two_year": {"value": 4.73, "label": "2-yr yield 4.73%"}})
    assert svg.count("<path") == 3 and "Fed decides Dec 9" in svg and "2-yr yield 4.73%" in svg
    ys = sorted(float(m) for m in __import__("re").findall(r'<text x="570" y="([\d.]+)"', svg))
    assert all(b - a >= 14 for a, b in zip(ys, ys[1:]))  # equal rates still get separate labels
    spots = [{"label": "Strait of Hormuz", "lat": 26.5, "lon": 56.3, "impact": 3, "moves": "oil", "outlets": 4},
             {"label": "Taiwan Strait", "lat": 24.3, "lon": 119.6, "impact": None, "moves": "chips", "outlets": 0}]
    m = world_map(spots)
    assert "Strait of Hormuz: moving markets" in m and "quiet in today" in m and world_map([]) == ""


# ---- whole editions ----------------------------------------------------------------

def test_watchlist_prices_and_friday_questions(tmp_path, client, monkeypatch):
    monkeypatch.setenv("MARKET_DATA_API_KEY", "test-av")
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    ed = run(date(2026, 11, 13), client=client, now_local=datetime(2026, 11, 13, 6, 30, tzinfo=tz()), eng=eng, out_dir=tmp_path)
    nvda = ed.json_["watchlist"]["rows"][0]
    assert (nvda["price"], nvda["change"], nvda["month"]) == ("$102.00", "+2.00%", "\u221215.0%")
    assert any(f["id"] == "NVDA" for f in ed.json_["facts"])
    assert ed.json_["calls"]["is_question_day"] and len(ed.json_["calls"]["open"]) == 3
    assert "Make your calls for the week" in ed.html


def test_sunday_is_the_week_in_review(tmp_path, client, key):
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    thursday = datetime(2026, 11, 12, 6, 30, tzinfo=tz())
    run(date(2026, 11, 12), client=client, now_local=thursday, eng=eng, out_dir=tmp_path, http=deepseek(*[{}] * 8))

    def reply(request):
        system = json.loads(request.content)["messages"][0]["content"]
        if "week in review" in system:
            body = {"week": [{"story": i, "headline": "Rates on hold", "line": "The central bank held rates again."} for i in (1, 2, 3)],
                    "deep_dive": {"story": 1, "title": "Why the central bank is waiting",
                                  "paragraphs": ["The central bank kept its benchmark rate where it was for another meeting and gave little away."] * 3,
                                  "takeaway": "A hold is a decision too."},
                    "long_read": 0, "long_read_why": ""}
        else:
            body = {"cards": [], "ai": [], "conflicts": []}
        return httpx.Response(200, json={"model": "deepseek-v4-pro", "usage": {}, "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}]})

    sunday = thursday + timedelta(days=3)
    ed = run(sunday.date(), client=client, now_local=sunday, eng=eng, out_dir=tmp_path,
             http=httpx.Client(transport=httpx.MockTransport(reply)))
    assert ed.json_["mode"] == "weekly" and ed.json_["flow"] is None
    assert ed.json_["weekly"]["deep_dive"]["title"] == "Why the central bank is waiting"
    for text in ("Sunday edition", "The week in three", "The deep dive", "A hold is a decision too."):
        assert text in ed.html
    assert "The big picture" not in ed.html
