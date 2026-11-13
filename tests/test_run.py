"""End-to-end: fixtures in, edition out, no network."""
import json
from datetime import date, datetime

from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, select

from app.models import Article, Edition, MarketPoint, Story
from app.pipeline.run import run, window
from app.settings import tz

NOW = datetime(2026, 11, 12, 6, 30, tzinfo=tz())  # Thursday 6:30 ET


def test_window_monday_reaches_back_to_friday():
    start, end = window(datetime(2026, 11, 16, 6, 30, tzinfo=tz()))
    assert start.strftime("%a %H:%M") == "Fri 06:30"
    start, _ = window(NOW)
    assert start.strftime("%a %H:%M") == "Wed 06:30"


def _engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'test.db'}")


def test_edition_without_keys_still_publishes(tmp_path, client):
    eng = _engine(tmp_path)
    ed = run(date(2026, 11, 12), client=client, now_local=NOW, eng=eng, out_dir=tmp_path)
    assert ed.status == "partial"
    joined = " | ".join(ed.warnings)
    assert "NYT_API_KEY not set" in joined and "FRED_API_KEY not set" in joined
    assert "NPR feed failed" in joined
    assert "Partial edition" in ed.html


def test_full_edition(tmp_path, client, monkeypatch):
    monkeypatch.setenv("NYT_API_KEY", "test-nyt")
    monkeypatch.setenv("FRED_API_KEY", "test-fred")
    eng = _engine(tmp_path)
    ed = run(date(2026, 11, 12), client=client, now_local=NOW, eng=eng, out_dir=tmp_path)

    data = ed.json_
    # rate story is carried by three outlets, so it leads
    assert data["stories"][0]["outlets"] == ["bbc", "guardian", "nyt"]
    titles = [s["title"] for s in data["stories"]]
    assert "Ceasefire talks resume in Geneva" in titles
    assert data["number"] == 1
    assert {m["symbol"] for m in data["markets"]} == {"SPX", "DJI", "IXIC", "N225"}
    assert "6,100.00" in ed.html and "+1.67%" in ed.html
    assert (tmp_path / "2026-11-12.html").exists()
    assert json.loads((tmp_path / "2026-11-12.json").read_text())["date"] == "2026-11-12"

    # re-running the same day replaces rather than duplicates
    run(date(2026, 11, 12), client=client, now_local=NOW, eng=eng, out_dir=tmp_path)
    with Session(eng) as s:
        assert len(s.exec(select(Story).where(Story.edition_date == date(2026, 11, 12))).all()) == len(titles)
        assert len(s.exec(select(Article)).all()) == 5
        assert len(s.exec(select(MarketPoint)).all()) == 4
        assert len(s.exec(select(Edition)).all()) == 1


def test_server_serves_latest(tmp_path, client, monkeypatch):
    eng = _engine(tmp_path)
    run(date(2026, 11, 12), client=client, now_local=NOW, eng=eng, out_dir=tmp_path)
    import app.db as db
    monkeypatch.setattr(db, "_engine", eng)
    import app.main as main
    monkeypatch.setattr(main, "engine", lambda: eng)
    with TestClient(main.app) as tc:
        assert "Morning Brief" in tc.get("/").text
        assert tc.get("/edition/2026-11-12").status_code == 200
        assert tc.get("/edition/2026-11-11").status_code == 404
        assert tc.get("/api/editions").json()[0]["date"] == "2026-11-12"
        assert tc.get("/api/edition/2026-11-12").json()["number"] == 1
        assert "2026-11-12" in tc.get("/archive").text
