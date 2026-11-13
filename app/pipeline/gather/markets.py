"""Daily index closes. Provider: FRED (free key, official, ~1 day lag).

Kept behind one function so a different provider (Alpha Vantage, a paid
intraday feed) can slot in once that open question is decided.
"""
from __future__ import annotations

from datetime import date

import httpx

from app.pipeline.gather import RawMarketPoint

FRED_OBS = "https://api.stlouisfed.org/fred/series/observations"


def fetch_fred_closes(client: httpx.Client, api_key: str, indexes: list[dict]) -> list[RawMarketPoint]:
    out = []
    for idx in indexes:
        resp = client.get(FRED_OBS, params={
            "series_id": idx["fred_series"], "api_key": api_key, "file_type": "json",
            "sort_order": "desc", "limit": 10,
        })
        resp.raise_for_status()
        point = parse_fred_latest(resp.json(), idx["symbol"])
        if point:
            out.append(point)
    return out


def parse_fred_latest(payload: dict, symbol: str) -> RawMarketPoint | None:
    """Latest close plus % change vs the previous trading day. FRED marks
    holidays/missing days with "." — skip those, never invent a value."""
    rows = [o for o in payload.get("observations", []) if o.get("value") not in (None, "", ".")]
    rows.sort(key=lambda o: o["date"], reverse=True)
    if not rows:
        return None
    latest = float(rows[0]["value"])
    change = None
    if len(rows) > 1:
        prev = float(rows[1]["value"])
        change = round((latest - prev) / prev * 100, 2) if prev else None
    return RawMarketPoint(
        symbol=symbol, date=date.fromisoformat(rows[0]["date"]),
        close=latest, change_pct=change, source_id="fred",
    )
