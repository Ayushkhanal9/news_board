"""Edition JSON -> HTML. The JSON is the single input (charts are drawn from
its rows here), so a stored edition re-renders identically."""
from __future__ import annotations

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.pipeline.visuals.bars import daily_change
from app.pipeline.visuals.line import trend
from app.pipeline.visuals.ratepath import rate_path
from app.pipeline.visuals.sankey import flow_svg
from app.pipeline.visuals.spark import spark
from app.pipeline.visuals.worldmap import world_map
from app.settings import ROOT

TEMPLATES = ROOT / "app" / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
# a story's tone in the big picture also colors its square in "Today in five"
TONE_CLASS = {"bad": "down", "risk": "warn", "progress": "up"}


def _css() -> str:
    return (TEMPLATES / "base.css").read_text()


def render_edition(edition_json: dict) -> str:
    e = edition_json
    markets = e.get("markets") or {}
    flow = e.get("flow")
    sparks = [spark(p["points"], p["label"]) for p in (e.get("sparks") or {}).get("panels", [])]
    watch = [spark(r["points"], r["ticker"], "${:,.2f}") for r in (e.get("watchlist") or {}).get("rows", [])]
    return _env.get_template("brief.html").render(
        e=e,
        css=_css(),
        bars_svg=daily_change(markets.get("bars", [])),
        trend_svg=trend(e.get("trend")),
        flow_svg=flow_svg(flow),
        spark_svgs=sparks,
        watch_svgs=watch,
        ratepath_svg=rate_path(e.get("ratepath")),
        map_svg=world_map(e.get("hotspots")),
        tones={ev["url"]: ev["tone"] for ev in (flow or {}).get("events", [])},
        tone_class=TONE_CLASS,
    )


def render_archive(editions: list[dict]) -> str:
    return _env.get_template("archive.html").render(editions=editions, css=_css())


def render_concepts(concepts: list[dict]) -> str:
    return _env.get_template("concepts.html").render(concepts=concepts, css=_css())
