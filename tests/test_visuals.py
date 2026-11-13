import re

from app.pipeline.visuals import nice_ticks, signed
from app.pipeline.visuals.bars import daily_change
from app.pipeline.visuals.line import trend

BARS = [
    {"label": "Nasdaq", "change_pct": 1.6, "date_text": "Wed Nov 11", "close_text": "25,466.19"},
    {"label": "Nikkei (Thu)", "change_pct": -0.7, "date_text": "Thu Nov 12", "close_text": "60,819.36"},
]


def test_signed_uses_a_real_minus():
    assert signed(1.6) == "+1.60%"
    assert signed(-0.7) == "−0.70%"
    assert signed(0.001) == "0.00%"


def test_nice_ticks_cover_the_range():
    ticks = nice_ticks(-0.7, 1.6, 3)
    assert ticks[0] <= -0.7 and ticks[-1] >= 1.6 and 0 in ticks


def test_bars_draw_one_bar_per_row_with_direction():
    svg = daily_change(BARS)
    assert svg.count("<rect") == 2
    assert 'class="s-up"' in svg and 'class="s-down"' in svg
    assert "+1.60%" in svg and "−0.70%" in svg
    assert "<title>Nasdaq: +1.60% on Wed Nov 11, close 25,466.19</title>" in svg


def test_bars_skip_rows_without_a_change_and_never_invent_one():
    assert daily_change([]) == ""
    assert daily_change([{"label": "X", "change_pct": None}]) == ""


def test_trend_plots_exactly_the_given_points():
    pts = [{"date": f"2026-11-{d:02d}", "close": 7500 + d} for d in (2, 3, 4, 5, 6, 9, 10)]
    svg = trend({"name": "S&P 500", "points": pts})
    polyline = re.search(r'<polyline points="([^"]+)"', svg).group(1)
    assert len(polyline.split()) == len(pts)
    assert svg.count('fill="transparent"') == len(pts)  # one hover target per real point
    assert "7,510.00" in svg  # the last close is labeled


def test_trend_needs_two_points():
    assert trend({"name": "S&P 500", "points": [{"date": "2026-11-02", "close": 1.0}]}) == ""
    assert trend(None) == ""
