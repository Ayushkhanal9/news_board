"""Policy rates as step lines over two years, with the next decision marked
and the 2-year Treasury yield as the market's read of where rates are heading."""
from __future__ import annotations

from datetime import date

from app.pipeline.visuals import escape, nice_ticks

W, H = 720, 300
LEFT, RIGHT, TOP, BOTTOM = 52, 560, 22, 250


def _spread(labels: list[dict], gap: float = 15) -> None:
    """Push label y positions apart so they never overlap."""
    labels.sort(key=lambda lb: lb["y"])
    for i in range(1, len(labels)):
        if labels[i]["y"] - labels[i - 1]["y"] < gap:
            labels[i]["y"] = labels[i - 1]["y"] + gap


def rate_path(data: dict | None) -> str:
    """data: {start, today, end, series: [{name, label, main, steps: [[date, value]]}],
    next: {date, label} | None, two_year: {value, label} | None}"""
    if not data or not data.get("series"):
        return ""
    start, today, end = (date.fromisoformat(data[k]) for k in ("start", "today", "end"))
    span = max((end - start).days, 1)
    values = [v for s in data["series"] for _, v in s["steps"]]
    if data.get("two_year"):
        values.append(data["two_year"]["value"])
    ticks = nice_ticks(min(values), max(values), 4)
    lo, hi = ticks[0], ticks[-1]

    def x(d: date) -> float:
        return LEFT + (min(max(d, start), end) - start).days / span * (RIGHT - LEFT)

    def y(v: float) -> float:
        return BOTTOM - (v - lo) / (hi - lo) * (BOTTOM - TOP)

    aria = "Policy rates over two years. " + " ".join(f"{s['label']}." for s in data["series"])
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(aria)}">']
    for t in ticks:
        out.append(f'<line x1="{LEFT}" y1="{y(t):.1f}" x2="{RIGHT}" y2="{y(t):.1f}" class="s-grid"/>')
        out.append(f'<text x="{LEFT - 8}" y="{y(t) + 4:.1f}" text-anchor="end" class="s-muted t-mono">{t:g}%</text>')
    # the stretch after today is the future: shade it
    out.append(f'<rect x="{x(today):.1f}" y="{TOP}" width="{RIGHT - x(today):.1f}" height="{BOTTOM - TOP}" style="fill:var(--rule);fill-opacity:.35"/>')
    marks = {date(yr, 1, 1) for yr in (start.year + 1, today.year)
             if (date(yr, 1, 1) - start).days > 100 and (today - date(yr, 1, 1)).days > 100}
    for label_date in sorted(marks | {start, today}):
        text = f"{label_date:%b %Y}" if label_date != today else "Today"
        out.append(f'<text x="{x(label_date):.1f}" y="{BOTTOM + 18}" text-anchor="middle" class="s-muted t-mono">{text}</text>')

    labels = []
    for s in sorted(data["series"], key=lambda s: s.get("main", False)):  # main line drawn last, on top
        steps = [(date.fromisoformat(d), v) for d, v in s["steps"]]
        steps = [(max(d, start), v) for d, v in steps]
        d_attr = f"M{x(steps[0][0]):.1f},{y(steps[0][1]):.1f}"
        for d, v in steps[1:]:
            d_attr += f" H{x(d):.1f} V{y(v):.1f}"
        d_attr += f" H{x(today):.1f}"
        style = ("stroke:var(--accent);stroke-width:2.5" if s.get("main") else "stroke:var(--muted);stroke-width:1.5")
        out.append(f'<path d="{d_attr}" style="{style};fill:none"><title>{escape(s["label"])}</title></path>')
        labels.append({"y": y(steps[-1][1]), "text": s["label"], "cls": "s-ink t-md" if s.get("main") else "s-muted t-sm",
                       "from": (x(today), y(steps[-1][1]))})
    if data.get("two_year"):
        ty = data["two_year"]
        cx, cy = x(today), y(ty["value"])
        out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" style="fill:var(--sheet);stroke:var(--warn);stroke-width:2.5"/>')
        labels.append({"y": cy, "text": ty["label"], "cls": "s-warn t-sm", "from": (cx, cy)})
    if data.get("next"):
        nd = date.fromisoformat(data["next"]["date"])
        out.append(f'<line x1="{x(nd):.1f}" y1="{TOP}" x2="{x(nd):.1f}" y2="{BOTTOM}" style="stroke:var(--ink);stroke-width:1.2;stroke-dasharray:3 3"/>')
        out.append(f'<text x="{x(nd):.1f}" y="{BOTTOM + 34}" text-anchor="middle" class="s-ink t-mono">{escape(data["next"]["label"])}</text>')
    _spread(labels)
    for lb in labels:
        out.append(f'<line x1="{lb["from"][0] + 6:.1f}" y1="{lb["from"][1]:.1f}" x2="{RIGHT + 6}" y2="{lb["y"]:.1f}" class="s-grid"/>')
        out.append(f'<text x="{RIGHT + 10}" y="{lb["y"] + 4:.1f}" class="{lb["cls"]} halo">{escape(lb["text"])}</text>')
    out.append("</svg>")
    return "\n".join(out)
