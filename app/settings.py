"""Load config/config.yaml and .env."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@lru_cache
def config() -> dict:
    with open(ROOT / "config" / "config.yaml") as f:
        return yaml.safe_load(f)


@lru_cache
def calendar() -> dict:
    """Scheduled events from official calendars (config/calendar.yaml)."""
    with open(ROOT / "config" / "calendar.yaml") as f:
        return yaml.safe_load(f) or {}


def tz() -> ZoneInfo:
    return ZoneInfo(config().get("timezone", "America/New_York"))


def env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def database_url() -> str:
    url = env("DATABASE_URL") or "sqlite:///data/brief.db"
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        # make relative sqlite paths relative to the repo, not the cwd
        path = ROOT / url.removeprefix("sqlite:///")
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
    return url
