"""Hand-built SVG helpers in the reference page's style. They take rows that
came from the database (via the edition JSON) and never invent points.
Colors come from the page's CSS tokens through the s-* classes."""
from __future__ import annotations

import math
from html import escape

MINUS = "−"

__all__ = ["MINUS", "escape", "nice_ticks", "signed"]


def signed(v: float, digits: int = 2, suffix: str = "%") -> str:
    """+1.60% / −0.71% / 0.00% with a real minus sign."""
    body = f"{abs(v):.{digits}f}{suffix}"
    if round(v, digits) == 0:
        return body
    return ("+" if v > 0 else MINUS) + body


def _nice_step(raw: float) -> float:
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag + 1e-12:
            return m * mag
    return 10 * mag


def nice_ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    """Round tick values covering [lo, hi] in about n steps."""
    if hi <= lo:
        hi = lo + (abs(lo) * 0.01 or 1.0)
    step = _nice_step((hi - lo) / n)
    t0 = math.floor(lo / step + 1e-9) * step
    t1 = math.ceil(hi / step - 1e-9) * step
    count = int(round((t1 - t0) / step))
    return [round(t0 + i * step, 10) for i in range(count + 1)]
