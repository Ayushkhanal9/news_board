from __future__ import annotations

from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine

from app import models  # noqa: F401  (registers tables)
from app.settings import database_url

_engine: Engine | None = None


def engine() -> Engine:
    global _engine
    if _engine is None:
        # No pooled connections: `git pull` replaces brief.db, and a held-open
        # connection would keep serving the old file.
        _engine = create_engine(database_url(), poolclass=NullPool)
    return _engine


def init_db(eng: Engine | None = None) -> None:
    SQLModel.metadata.create_all(eng or engine())


def session(eng: Engine | None = None) -> Session:
    return Session(eng or engine())
