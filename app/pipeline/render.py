"""Edition JSON -> HTML. The JSON is the single input, so a stored edition
re-renders identically (golden-file tests rely on this)."""
from __future__ import annotations

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.settings import ROOT

TEMPLATES = ROOT / "app" / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))


def render_edition(edition_json: dict) -> str:
    css = (TEMPLATES / "base.css").read_text()
    return _env.get_template("brief.html").render(e=edition_json, css=css)


def render_archive(editions: list[dict]) -> str:
    css = (TEMPLATES / "base.css").read_text()
    return _env.get_template("archive.html").render(editions=editions, css=css)
