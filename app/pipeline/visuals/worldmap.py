"""World map with hotspots. Land outline: Natural Earth 1:110m (public
domain), equirectangular. A hotspot's dot grows with its market impact."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.pipeline.visuals import escape

W, H = 720, 330
LAT_TOP, LAT_BOTTOM = 84, -58
IMPACT = {3: ("var(--down)", 13, "moving markets"), 2: ("var(--warn)", 9.5, "a live risk"), 1: ("var(--accent)", 6.5, "little market effect")}


@lru_cache
def _land() -> str:
    return (Path(__file__).parent / "data" / "world_land.txt").read_text()


def project(lon: float, lat: float) -> tuple[float, float]:
    return (lon + 180) / 360 * W, (LAT_TOP - lat) / (LAT_TOP - LAT_BOTTOM) * H


def world_map(spots: list[dict] | None) -> str:
    """spots: [{label, lat, lon, impact: 1-3 | None, moves, outlets, side?}]"""
    if not spots:
        return ""
    live = [s for s in spots if s.get("impact")]
    aria = "World map of hotspots. " + ("; ".join(f"{s['label']}: {IMPACT[s['impact']][2]}" for s in live) or "No hotspot in today's coverage") + "."
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(aria)}">',
           f'<path d="{_land()}" style="fill:var(--rule);stroke:var(--sheet);stroke-width:.5"/>']
    for s in sorted(spots, key=lambda s: -(s.get("impact") or 0)):  # small dots on top of big ones
        cx, cy = project(s["lon"], s["lat"])
        left = s.get("side") == "left"
        if s.get("impact"):
            color, r, meaning = IMPACT[s["impact"]]
            tip = f"{s['label']}: {meaning}; moves {s['moves']}; {s['outlets']} outlet{'s' if s['outlets'] != 1 else ''} today"
            out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" style="fill:{color};fill-opacity:.3;stroke:{color};stroke-width:1.5"><title>{escape(tip)}</title></circle>')
            out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="2.5" style="fill:{color}"/>')
            tx = cx - r - 5 if left else cx + r + 5
            out.append(f'<text x="{tx:.1f}" y="{cy + 4:.1f}" text-anchor="{"end" if left else "start"}" class="s-ink t-md halo">{escape(s["label"])}</text>')
        else:
            out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3" style="fill:var(--sheet);stroke:var(--muted);stroke-width:1.2"><title>{escape(s["label"])}: quiet in today\'s coverage</title></circle>')
            tx = cx - 7 if left else cx + 7
            out.append(f'<text x="{tx:.1f}" y="{cy + 4:.1f}" text-anchor="{"end" if left else "start"}" class="s-muted t-sm halo">{escape(s["label"])}</text>')
    out.append("</svg>")
    return "\n".join(out)
