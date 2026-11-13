"""One-series line chart of daily closes, in the "story of the day" style:
labeled first/last/high/low points, gaps for days without a figure."""
from __future__ import annotations

from datetime import date

from app.pipeline.visuals import escape, nice_ticks

W, H = 720, 236
LEFT, RIGHT, TOP, BOTTOM = 70, 690, 24, 200


def _fmt(v: float, decimals: int) -> str:
    return f"{v:,.{decimals}f}"


def trend(data: dict | None) -> str:
    """data: {name, points: [{date, close}], decimals?, prefix?}"""
    if not data:
        return ""
    pts = [(date.fromisoformat(p["date"]), float(p["close"])) for p in data.get("points", [])]
    if len(pts) < 2:
        return ""
    decimals = data.get("decimals", 2)
    prefix = data.get("prefix", "")
    d0, d1 = pts[0][0], pts[-1][0]
    span = max((d1 - d0).days, 1)
    vals = [v for _, v in pts]
    ticks = nice_ticks(min(vals), max(vals), 4)
    lo, hi = ticks[0], ticks[-1]

    def x(d: date) -> float:
        return LEFT + (d - d0).days / span * (RIGHT - LEFT)

    def y(v: float) -> float:
        return BOTTOM - (v - lo) / (hi - lo) * (BOTTOM - TOP)

    tick_dec = 0 if all(float(t).is_integer() for t in ticks) else decimals
    first, last = pts[0], pts[-1]
    aria = (f"{data['name']} daily closes from {d0:%b %-d} to {d1:%b %-d}: "
            f"{prefix}{_fmt(first[1], decimals)} to {prefix}{_fmt(last[1], decimals)}, "
            f"high {prefix}{_fmt(max(vals), decimals)}, low {prefix}{_fmt(min(vals), decimals)}.")
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(aria)}">']
    for t in ticks:
        out.append(f'<line x1="{LEFT - 10}" y1="{y(t):.1f}" x2="{RIGHT + 10}" y2="{y(t):.1f}" class="s-grid"/>')
        out.append(f'<text x="{LEFT - 16}" y="{y(t) + 4:.1f}" text-anchor="end" class="s-muted t-mono">{prefix}{_fmt(t, tick_dec)}</text>')

    n = len(pts)
    for i in sorted({round(k * (n - 1) / 4) for k in range(5)}):
        out.append(f'<text x="{x(pts[i][0]):.1f}" y="{BOTTOM + 22}" text-anchor="middle" class="s-muted t-mono">{pts[i][0]:%b %-d}</text>')

    line = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in pts)
    out.append(f'<polyline points="{line}" class="s-line"/>')

    # Label first, last, high and low; drop a label that would collide.
    hi_i = max(range(n), key=lambda i: vals[i])
    lo_i = min(range(n), key=lambda i: vals[i])
    placed: list[tuple[float, float]] = []
    for i, role in ((n - 1, "last"), (hi_i, "high"), (lo_i, "low"), (0, "first")):
        d, v = pts[i]
        cx, cy = x(d), y(v)
        below = role == "low" or (role in ("first", "last") and i == lo_i)
        ty = cy + 20 if below else cy - 11
        anchor, tx = "middle", cx
        if cx > RIGHT - 60:
            anchor, tx = "end", cx + 4
        elif cx < LEFT + 60:
            anchor, tx = "start", cx - 4
        if any(abs(tx - px) < 72 and abs(ty - py) < 15 for px, py in placed):
            continue
        placed.append((tx, ty))
        out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" class="s-acc"/>')
        out.append(f'<text x="{tx:.1f}" y="{ty:.1f}" text-anchor="{anchor}" class="s-ink t-mono halo">{prefix}{_fmt(v, decimals)}</text>')

    # Invisible hover targets, one per real data point.
    for d, v in pts:
        out.append(f'<circle cx="{x(d):.1f}" cy="{y(v):.1f}" r="9" fill="transparent">'
                   f'<title>{d:%a %b %-d}: {prefix}{_fmt(v, decimals)}</title></circle>')
    out.append("</svg>")
    return "\n".join(out)
