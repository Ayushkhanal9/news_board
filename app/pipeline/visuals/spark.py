"""Small one-month trend line for the markets strip: the line, a dashed
baseline at the month's first value, and a dot on the latest reading."""
from __future__ import annotations

from datetime import date

from app.pipeline.visuals import escape

W, H, PAD = 220, 56, 6


def spark(points: list[dict], label: str = "", fmt: str = "{:,.2f}") -> str:
    """points: [{date, close}] oldest first."""
    pts = [(date.fromisoformat(p["date"]), float(p["close"])) for p in points]
    if len(pts) < 2:
        return ""
    d0, d1 = pts[0][0], pts[-1][0]
    span = max((d1 - d0).days, 1)
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or abs(hi) * 0.01 or 1.0

    def x(d: date) -> float:
        return PAD + (d - d0).days / span * (W - 2 * PAD - 4)

    def y(v: float) -> float:
        return H - PAD - (v - lo) / rng * (H - 2 * PAD)

    line = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in pts)
    tip = (f"{label}: {fmt.format(pts[0][1])} on {d0:%b %-d} to {fmt.format(pts[-1][1])} on {d1:%b %-d}; "
           f"high {fmt.format(hi)}, low {fmt.format(lo)}")
    return (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(tip)}"><title>{escape(tip)}</title>'
            f'<line x1="{PAD}" y1="{y(pts[0][1]):.1f}" x2="{W - PAD}" y2="{y(pts[0][1]):.1f}" class="s-grid" stroke-dasharray="3 3"/>'
            f'<polyline points="{line}" class="s-line" style="stroke-width:2"/>'
            f'<circle cx="{x(d1):.1f}" cy="{y(pts[-1][1]):.1f}" r="3.5" class="s-acc"/></svg>')
