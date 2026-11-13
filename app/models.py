"""SQLModel tables. Built around the claim: the page shows nothing that
doesn't trace back to a claim (or market_point) with a source.

No `from __future__ import annotations` here: SQLModel needs real types.
"""
import datetime as dt
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SourceKind(str, Enum):
    wire = "wire"
    paper = "paper"
    primary = "primary"
    api = "api"
    newsletter = "newsletter"


class ClaimStatus(str, Enum):
    confirmed = "confirmed"
    reported = "reported"
    developing = "developing"


class Session_(str, Enum):  # trading session; underscore avoids clashing with sqlmodel.Session
    close = "close"
    intraday = "intraday"
    premarket = "premarket"


class Source(SQLModel, table=True):
    id: str = Field(primary_key=True)  # stable slug, e.g. "bbc", "nyt", "fred"
    name: str
    kind: SourceKind
    url: Optional[str] = None
    tier: int = 3  # 1 primary > 2 wire > 3 paper > 4 digest
    owner: Optional[str] = None  # for counting independent outlets in verify.py


class Article(SQLModel, table=True):
    """Raw input, kept 30 days."""
    id: Optional[int] = Field(default=None, primary_key=True)
    source_id: str = Field(foreign_key="source.id", index=True)
    url: str = Field(unique=True)
    title: str
    published_at: datetime = Field(index=True)
    text_or_abstract: str = ""
    section: Optional[str] = None
    fetched_at: datetime = Field(default_factory=utcnow)


class Story(SQLModel, table=True):
    """One real-world event across many articles."""
    id: Optional[int] = Field(default=None, primary_key=True)
    edition_date: dt.date = Field(index=True)
    title: str
    region: Optional[str] = None
    topics: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    impact_score: float = 0.0
    article_ids: list[int] = Field(default_factory=list, sa_column=Column(JSON))


class Claim(SQLModel, table=True):
    """A checkable fact."""
    id: Optional[int] = Field(default=None, primary_key=True)
    story_id: int = Field(foreign_key="story.id", index=True)
    text: str
    value: Optional[float] = None
    unit: Optional[str] = None
    as_of: Optional[dt.date] = None
    source_ids: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    status: ClaimStatus = ClaimStatus.reported
    conflict_note: Optional[str] = None


class MarketPoint(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("symbol", "date", "session"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    symbol: str = Field(index=True)
    date: dt.date
    close: float
    change_pct: Optional[float] = None
    session: Session_ = Session_.close
    source_id: str = Field(foreign_key="source.id")


class Event(SQLModel, table=True):
    """Dated upcoming events for the agenda."""
    id: Optional[int] = Field(default=None, primary_key=True)
    date: dt.date = Field(index=True)
    title: str
    category: Optional[str] = None
    why: Optional[str] = None
    good_signal: Optional[str] = None
    bad_signal: Optional[str] = None
    source_id: Optional[str] = Field(default=None, foreign_key="source.id")


class Edition(SQLModel, table=True):
    """The published brief and its archive."""
    date: dt.date = Field(primary_key=True)
    number: int
    status: str = "draft"  # draft | published | partial
    html: str = ""
    json_: dict = Field(default_factory=dict, sa_column=Column("json", JSON))
    built_at: datetime = Field(default_factory=utcnow)
    warnings: list[str] = Field(default_factory=list, sa_column=Column(JSON))


class Concept(SQLModel, table=True):
    """One concept taught per edition; the growing list of mental models."""
    id: Optional[int] = Field(default=None, primary_key=True)
    date: dt.date = Field(index=True, unique=True)
    title: str
    body: dict = Field(default_factory=dict, sa_column=Column(JSON))


class Dossier(SQLModel, table=True):
    """Standing "who wants what" grid per conflict, updated as coverage arrives."""
    key: str = Field(primary_key=True)
    updated: dt.date
    body: dict = Field(default_factory=dict, sa_column=Column(JSON))


class Prediction(SQLModel, table=True):
    """A yes/no call the reader makes; settled later from stored data."""
    id: Optional[int] = Field(default=None, primary_key=True)
    created: dt.date = Field(index=True)
    question: str
    kind: str                      # "rate" | "level"
    params: dict = Field(default_factory=dict, sa_column=Column(JSON))
    resolve_date: dt.date
    my_call: Optional[str] = None  # "yes" | "no"
    answered_at: Optional[datetime] = None
    outcome: Optional[str] = None  # "yes" | "no"
    resolved_on: Optional[dt.date] = None
    detail: Optional[str] = None   # how it was settled, with the figures
