"""FastAPI: /, /edition/{date}, /archive, /api/*."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from sqlmodel import Session, select

from app.db import engine, init_db
from app.models import Edition
from pydantic import BaseModel

from app.pipeline import predictions, sections
from app.pipeline.render import render_archive, render_concepts
from app.settings import tz

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Morning Brief", lifespan=lifespan)


def _latest(s: Session) -> Edition | None:
    return s.exec(select(Edition).order_by(Edition.date.desc())).first()


@app.get("/", response_class=HTMLResponse)
def latest() -> str:
    with Session(engine()) as s:
        ed = _latest(s)
        if not ed:
            return render_archive([])
        return ed.html


@app.get("/edition/{day}", response_class=HTMLResponse)
def edition(day: date) -> str:
    with Session(engine()) as s:
        ed = s.get(Edition, day)
        if not ed:
            raise HTTPException(404, f"No edition for {day}")
        return ed.html


@app.get("/archive", response_class=HTMLResponse)
def archive() -> str:
    with Session(engine()) as s:
        eds = s.exec(select(Edition).order_by(Edition.date.desc())).all()
        return render_archive([{"date": e.date, "number": e.number, "status": e.status} for e in eds])


@app.get("/api/editions")
def api_editions() -> list[dict]:
    with Session(engine()) as s:
        eds = s.exec(select(Edition).order_by(Edition.date.desc())).all()
        return [{"date": e.date, "number": e.number, "status": e.status,
                 "built_at": e.built_at, "warnings": e.warnings} for e in eds]


@app.get("/api/edition/{day}")
def api_edition(day: date) -> dict:
    with Session(engine()) as s:
        ed = s.get(Edition, day)
        if not ed:
            raise HTTPException(404, f"No edition for {day}")
        return ed.json_


class Call(BaseModel):
    call: str  # "yes" | "no"


@app.get("/api/predictions")
def api_predictions() -> dict:
    with Session(engine()) as s:
        return predictions.snapshot(s, datetime.now(tz()).date(), predictions.load_answers())


@app.post("/api/predictions/{prediction_id}")
def api_answer(prediction_id: int, body: Call) -> dict:
    with Session(engine()) as s:
        today = datetime.now(tz()).date()
        # saved to data/answers.json, which the Mac's sync job commits for GitHub's build
        if not predictions.record_answer(s, prediction_id, body.call, today):
            raise HTTPException(400, "That question is closed, or the call was not yes or no")
        return predictions.snapshot(s, today, predictions.load_answers())


@app.get("/concepts", response_class=HTMLResponse)
def concepts() -> str:
    with Session(engine()) as s:
        return render_concepts(sections.concepts_list(s))
