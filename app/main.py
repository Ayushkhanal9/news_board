"""FastAPI: /, /edition/{date}, /archive, /api/*."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from sqlmodel import Session, select

from app.db import engine, init_db
from app.models import Edition
from app.pipeline.render import render_archive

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
