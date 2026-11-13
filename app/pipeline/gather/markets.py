"""Daily series for markets and central-bank rates, from keyless official sources.

- FRED's public CSV download (the "Download" button on fred.stlouisfed.org):
  index closes, Brent, FX, Treasury yields, Fed and ECB policy rates.
- Bank of Canada Valet API: the overnight rate target.

Kept behind `fetch_series` so a paid intraday feed can slot in once the
market-data open question is decided.
"""
from __future__ import annotations

import csv
import io
from datetime import date

import httpx

from app.pipeline.gather import RawMarketPoint, get

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
BOC_VALET = "https://www.bankofcanada.ca/valet/observations/{series}/json"
# FRED's edge drops connections for some custom user agents; the stock httpx one is accepted.
FRED_HEADERS = {"User-Agent": f"python-httpx/{httpx.__version__}"}

Rows = list[tuple[date, float]]


def fetch_series(client: httpx.Client, spec: dict, start: date) -> tuple[Rows, str]:
    """Return (rows, source_id) for one configured series."""
    if "fred" in spec:
        resp = get(client, FRED_CSV, params={"id": spec["fred"], "cosd": start.isoformat()}, headers=FRED_HEADERS)
        return parse_fred_csv(resp.text), "fred"
    if "boc" in spec:
        resp = get(client, BOC_VALET.format(series=spec["boc"]), params={"start_date": start.isoformat()})
        return parse_boc_valet(resp.json(), spec["boc"]), "boc"
    raise ValueError(f"{spec.get('symbol')}: no provider configured")


def parse_fred_csv(text: str) -> Rows:
    """FRED marks holidays and missing days with "." — skip them, never fill them."""
    reader = csv.reader(io.StringIO(text))
    header = next(reader, [])
    if len(header) < 2 or header[0] not in ("observation_date", "DATE"):
        raise ValueError("not a FRED CSV download")
    rows = [(date.fromisoformat(r[0]), float(r[1])) for r in reader if len(r) >= 2 and r[1] not in ("", ".")]
    return sorted(rows)


def parse_boc_valet(payload: dict, series: str) -> Rows:
    rows = []
    for obs in payload.get("observations", []):
        value = (obs.get(series) or {}).get("v")
        if value not in (None, ""):
            rows.append((date.fromisoformat(obs["d"]), float(value)))
    return sorted(rows)


def to_points(symbol: str, rows: Rows, source_id: str) -> list[RawMarketPoint]:
    """Attach % change vs the previous observation (None for the first)."""
    out, prev = [], None
    for day, value in rows:
        change = round((value - prev) / prev * 100, 2) if prev else None
        out.append(RawMarketPoint(symbol=symbol, date=day, close=value, change_pct=change, source_id=source_id))
        prev = value
    return out


# ---- single stocks: Alpha Vantage (free key) ---------------------------------

ALPHAVANTAGE = "https://www.alphavantage.co/query"


def fetch_stock(client: httpx.Client, symbol: str, api_key: str) -> Rows:
    resp = get(client, ALPHAVANTAGE, params={"function": "TIME_SERIES_DAILY", "symbol": symbol,
                                             "outputsize": "compact", "apikey": api_key})
    return parse_alphavantage_daily(resp.json())


def parse_alphavantage_daily(payload: dict) -> Rows:
    """Alpha Vantage answers 200 with a "Note"/"Information" message when the
    daily quota is used up, so a missing series is an error, not an empty list."""
    series = payload.get("Time Series (Daily)")
    if not isinstance(series, dict):
        reason = payload.get("Note") or payload.get("Information") or payload.get("Error Message") or "no data"
        raise ValueError(f"Alpha Vantage: {str(reason)[:120]}")
    return sorted((date.fromisoformat(day), float(bar["4. close"])) for day, bar in series.items())
