"""Flow (Sankey) diagram in the reference page's style: what happened ->
what it moves -> where it lands for you. Ribbons take the story's tone color
(red bad, amber risk, green progress, blue neutral); width is the weight."""
from __future__ import annotations

from collections import defaultdict

from app.pipeline.visuals import escape

W = 1000
UNIT, GAP, TOP = 17, 26, 48           # px per weight unit, gap between nodes, top of the band
X_EVENT, X_CHANNEL, X_DEST, BAR = 215, 505, 740, 12
BADGE_R = 10                          # the up/down badge between a destination bar and its label
EFFECT = {"good": "var(--up)", "bad": "var(--down)", "neutral": "var(--muted)", "mixed": "var(--muted)"}
EFFECT_WORDS = {"good": "good for you", "bad": "bad for you", "neutral": "neither good nor bad", "mixed": "mixed"}
TONE = {"bad": "var(--down)", "risk": "var(--warn)", "progress": "var(--up)", "neutral": "var(--accent)"}
WEIGHT_WORDS = {3: "major", 2: "notable", 1: "minor"}


def _ribbon(x0: float, a0: float, a1: float, x1: float, b0: float, b1: float, color: str, tip: str) -> str:
    mx = (x0 + x1) / 2
    d = (f"M{x0},{a0:.1f} C{mx:.1f},{a0:.1f} {mx:.1f},{b0:.1f} {x1},{b0:.1f} "
         f"L{x1},{b1:.1f} C{mx:.1f},{b1:.1f} {mx:.1f},{a1:.1f} {x0},{a1:.1f} Z")
    return f'<path d="{d}" style="fill:{color};fill-opacity:.22"><title>{escape(tip)}</title></path>'


def _labels(x: float, anchor: str, ymid: float, label: str, sub: str | None) -> str:
    if sub:
        return (f'<text x="{x}" y="{ymid - 3:.1f}" text-anchor="{anchor}" class="s-ink t-md halo">{escape(label)}</text>'
                f'<text x="{x}" y="{ymid + 14:.1f}" text-anchor="{anchor}" class="s-muted t-sm halo">{escape(sub)}</text>')
    return f'<text x="{x}" y="{ymid + 4.5:.1f}" text-anchor="{anchor}" class="s-ink t-md halo">{escape(label)}</text>'


def _badge(cx: float, cy: float, direction: str, eff: str, label: str) -> str:
    """A filled circle with a white arrow: which way the destination moves,
    colored by whether that helps the reader."""
    r = BADGE_R
    if direction in ("up", "down"):
        s = -1 if direction == "up" else 1   # arrow tip toward s * r
        pts = [(0, s * 6.5), (5.5, s * 0.5), (2.4, s * 0.5), (2.4, -s * 6), (-2.4, -s * 6), (-2.4, s * 0.5), (-5.5, s * 0.5)]
        mark = '<polygon points="' + " ".join(f"{cx + x:.1f},{cy + y:.1f}" for x, y in pts) + '" style="fill:var(--sheet)"/>'
        words = f"{label}: {direction}, {EFFECT_WORDS[eff]}"
    else:
        mark = f'<rect x="{cx - 5:.1f}" y="{cy - 1.5:.1f}" width="10" height="3" rx="1" style="fill:var(--sheet)"/>'
        words = f"{label}: mixed"
    return (f'<g class="badge"><title>{escape(words)}</title>'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" style="fill:{EFFECT.get(eff, EFFECT["mixed"])}"/>{mark}</g>')


def flow_svg(flow: dict | None) -> str:
    """flow: the validated plan from pipeline/flow.py (events, channels,
    destinations and paths, each column already in display order)."""
    if not flow or not flow.get("paths"):
        return ""
    events, channels, dests, paths = flow["events"], flow["channels"], flow["destinations"], flow["paths"]
    ev_i = {e["key"]: i for i, e in enumerate(events)}
    ch_i = {c["id"]: i for i, c in enumerate(channels)}
    de_i = {d["id"]: i for i, d in enumerate(dests)}
    ev_label = {e["key"]: e["label"] for e in events}
    ch_label = {c["id"]: c["label"] for c in channels}
    de_label = {d["id"]: d["label"] for d in dests}
    color = {e["key"]: TONE.get(e["tone"], TONE["neutral"]) for e in events}

    # one ribbon per (story, channel) on the left and per (channel, destination, story) on the right
    left: dict[tuple, int] = defaultdict(int)
    right: dict[tuple, int] = defaultdict(int)
    for p in paths:
        left[(p["event"], p["channel"])] += p["weight"]
        right[(p["channel"], p["lands"], p["event"])] += p["weight"]

    size: dict[tuple, int] = defaultdict(int)
    for (e, c), w in left.items():
        size[("e", e)] += w
        size[("c", c)] += w
    for (_, d, _), w in right.items():
        size[("d", d)] += w

    cols = {"e": [e["key"] for e in events], "c": [c["id"] for c in channels], "d": [d["id"] for d in dests]}
    totals = {k: sum(size[(k, key)] * UNIT for key in keys) + GAP * (len(keys) - 1) for k, keys in cols.items()}
    band = max(totals.values())
    top: dict[tuple, float] = {}
    for kind, keys in cols.items():
        y = TOP + (band - totals[kind]) / 2  # center each column in the band
        for key in keys:
            top[(kind, key)] = y
            y += size[(kind, key)] * UNIT + GAP

    # Stack ribbon ends inside each node in the order of the node they connect
    # to, so ribbons leave and arrive without crossing more than they must.
    ribbons = []
    out_at, in_at = dict(top), dict(top)
    for (e, c), w in sorted(left.items(), key=lambda kv: (ev_i[kv[0][0]], ch_i[kv[0][1]])):
        a0, b0 = out_at[("e", e)], in_at[("c", c)]
        out_at[("e", e)] += w * UNIT
        in_at[("c", c)] += w * UNIT
        ribbons.append(_ribbon(X_EVENT + BAR, a0, a0 + w * UNIT, X_CHANNEL, b0, b0 + w * UNIT, color[e],
                               f"{ev_label[e]} → {ch_label[c]} ({WEIGHT_WORDS.get(w, 'major')})"))
    starts = {}
    out_at = dict(top)
    for key, w in sorted(right.items(), key=lambda kv: (ch_i[kv[0][0]], de_i[kv[0][1]], ev_i[kv[0][2]])):
        starts[key] = out_at[("c", key[0])]
        out_at[("c", key[0])] += w * UNIT
    in_at = dict(top)
    for key, w in sorted(right.items(), key=lambda kv: (de_i[kv[0][1]], ch_i[kv[0][0]], ev_i[kv[0][2]])):
        c, d, e = key
        b0 = in_at[("d", d)]
        in_at[("d", d)] += w * UNIT
        a0 = starts[key]
        ribbons.append(_ribbon(X_CHANNEL + BAR, a0, a0 + w * UNIT, X_DEST, b0, b0 + w * UNIT, color[e],
                               f"{ch_label[c]} → {de_label[d]} ({ev_label[e]})"))

    # a channel bar takes the color of the story that feeds it most
    feed: dict[str, list] = defaultdict(list)
    for (e, c), w in left.items():
        feed[c].append((-w, ev_i[e], e))
    nodes, labels = [], []
    for e in events:
        y, h = top[("e", e["key"])], size[("e", e["key"])] * UNIT
        nodes.append(f'<rect x="{X_EVENT}" y="{y:.1f}" width="{BAR}" height="{h}" style="fill:{color[e["key"]]}"/>')
        labels.append(_labels(X_EVENT - 10, "end", y + h / 2, e["label"], e.get("detail")))
    for c in channels:
        y, h = top[("c", c["id"])], size[("c", c["id"])] * UNIT
        nodes.append(f'<rect x="{X_CHANNEL}" y="{y:.1f}" width="{BAR}" height="{h}" style="fill:{color[min(feed[c["id"]])[2]]}"/>')
        labels.append(_labels(X_CHANNEL + BAR + 10, "start", y + h / 2, c["label"], c.get("sub")))
    for d in dests:
        y, h = top[("d", d["id"])], size[("d", d["id"])] * UNIT
        nodes.append(f'<rect x="{X_DEST}" y="{y:.1f}" width="{BAR}" height="{h}" style="fill:var(--ink)"/>')
        if "direction" in d:
            nodes.append(_badge(X_DEST + BAR + 8 + BADGE_R, y + h / 2, d["direction"], d.get("effect", "mixed"), d["label"]))
            labels.append(_labels(X_DEST + BAR + 16 + 2 * BADGE_R, "start", y + h / 2, d["label"], d.get("sub")))
        else:  # editions built before the badges
            labels.append(_labels(X_DEST + BAR + 10, "start", y + h / 2, d["label"], d.get("sub")))

    summary = "; ".join(
        f"{e['label']} moves {', '.join(ch_label[c] for (ee, c) in left if ee == e['key'])}, landing on "
        f"{', '.join(sorted({de_label[d] for (c, d, ee) in right if ee == e['key']}))}" for e in events)
    height = TOP + band + 18
    head = (f'<text x="{X_EVENT + BAR}" y="22" text-anchor="end" class="s-muted t-mono">WHAT HAPPENED</text>'
            f'<text x="{X_CHANNEL}" y="22" class="s-muted t-mono">WHAT IT MOVES</text>'
            f'<text x="{X_DEST}" y="22" class="s-muted t-mono">WHERE IT LANDS FOR YOU</text>')
    return "\n".join([f'<svg viewBox="0 0 {W} {height:.0f}" role="img" aria-label="{escape("Flow diagram. " + summary + ".")}">',
                      head, *ribbons, *nodes, *labels, "</svg>"])
