"""Horizontal bars of daily % change: green up, red down, one zero line."""
from __future__ import annotations

from app.pipeline.visuals import escape, nice_ticks, signed

W, LEFT, RIGHT = 680, 130, 600
TOP, ROW_H, BAR_H = 10, 32, 20


def _tick_label(t: float) -> str:
    if t == 0:
        return "0"
    return signed(t, digits=0 if float(t).is_integer() else 1)


def daily_change(rows: list[dict]) -> str:
    """rows: [{label, change_pct, date, close, approx?}] in display order."""
    rows = [r for r in rows if r.get("change_pct") is not None]
    if not rows:
        return ""
    vals = [r["change_pct"] for r in rows]
    ticks = nice_ticks(min(0.0, *vals), max(0.0, *vals), 3)
    lo, hi = ticks[0], ticks[-1]
    bottom = TOP + len(rows) * ROW_H
    height = bottom + 30

    def x(v: float) -> float:
        return LEFT + (v - lo) / (hi - lo) * (RIGHT - LEFT)

    zero = x(0)
    aria = "Bar chart of daily percent change: " + ", ".join(
        f"{r['label']} {signed(r['change_pct'])}" for r in rows)
    out = [f'<svg viewBox="0 0 {W} {height}" role="img" aria-label="{escape(aria)}">']
    for t in ticks:
        style = 'style="stroke:var(--muted);stroke-width:1.2"' if t == 0 else 'class="s-grid"'
        out.append(f'<line x1="{x(t):.1f}" y1="{TOP}" x2="{x(t):.1f}" y2="{bottom}" {style}/>')
        out.append(f'<text x="{x(t):.1f}" y="{bottom + 20}" text-anchor="middle" class="s-muted t-mono">{_tick_label(t)}</text>')
    for i, r in enumerate(rows):
        v = r["change_pct"]
        y = TOP + i * ROW_H + (ROW_H - BAR_H) / 2
        x0, x1 = sorted((zero, x(v)))
        width = max(x1 - x0, 1.5)  # a sliver stays visible for a flat day
        approx = "≈" if r.get("approx") else ""
        value = f"{approx}{signed(v)}"
        tip = f"{r['label']}: {value} on {r['date_text']}, close {r['close_text']}"
        label_x = x(v) + 6 if v >= 0 else zero + 8
        out.append(f'<text x="{LEFT - 10}" y="{y + 14.5:.1f}" text-anchor="end" class="s-ink t-sm">{escape(r["label"])}</text>')
        out.append(f'<rect x="{x0:.1f}" y="{y:.1f}" width="{width:.1f}" height="{BAR_H}" rx="3" '
                   f'class="{"s-up" if v >= 0 else "s-down"}"><title>{escape(tip)}</title></rect>')
        out.append(f'<text x="{label_x:.1f}" y="{y + 14.5:.1f}" class="s-ink t-mono">{value}</text>')
    out.append("</svg>")
    return "\n".join(out)
