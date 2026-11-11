"""External data providers for research agents 04/05/06.

Design principles:
- All endpoints are free, read-only, no API key required (verified live).
- Every fetch is wrapped in fail-open: on any error/timeout/non-JSON the
  provider returns {} / [] and never raises, so the brain degrades to
  price-only agents rather than crashing.
- Results are cached with a freshness TTL. The brain evaluates per closed
  bar; without caching a 3700-bar replay would make thousands of network
  calls. TTLs match real data cadence:
    * economic calendar  -> 30 min (scheduled releases, next-day granularity)
    * COT positioning     -> 24 h  (released weekly, Friday)
    * World Bank macro    -> 24 h  (annual data, slow-moving)
- Responses are bounded (max bytes read, max rows kept, max age accepted).
- No credentials are used or stored here (endpoints are keyless).

Mapping to agent schemas:
- agent_04 (News/events): expects context["events"] = list of dicts with
  keys impact/time/date. We map FXMacroData calendar rows ->
  {impact: event_importance, time: announcement_datetime_utc,
   date: date, title: name}.
- agent_05 (Sentiment): expects context["sentiment_data"] = dict of
  source -> {"sentiment": float in [-1, 1]}. We map CFTC COT z-scores
  (noncommercial_net_zscore) to a [-1, 1] sentiment per currency.
- agent_06 (Fundamental): expects context["fundamental_data"] = dict with
  growth_rate, inflation_rate, unemployment, debt_to_gdp. We fetch the
  four World Bank indicators for the pair's economy (default US).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

# ---------------------------------------------------------------------------
# Defaults (all keyless, verified 2026-11-08)
# ---------------------------------------------------------------------------

WORLD_BANK_URL = "https://api.worldbank.org/v2/country"
FXMACRODATA_CALENDAR = "https://api.fxmacrodata.com/v1/calendar"
FXMACRODATA_COT = "https://api.fxmacrodata.com/v1/cot"

# World Bank indicator codes -> agent_06 field names.
WORLD_BANK_INDICATORS = {
    "growth_rate": "NY.GDP.MKTP.KD.ZG",
    "inflation_rate": "FP.CPI.TOTL.ZG",
    "unemployment": "SL.UEM.TOTL.ZS",
    "debt_to_gdp": "GC.DOD.TOTL.GD.ZS",
}

# Currency -> country ISO2 (for World Bank). Quote-side default.
CURRENCY_COUNTRY = {
    "USD": "US", "EUR": "EU", "GBP": "GB", "JPY": "JP", "CAD": "CA",
    "AUD": "AU", "NZD": "NZ", "CHF": "CH", "XAU": "US", "XAG": "US",
}

# TTLs (seconds)
_TTL_CALENDAR = 1800
_TTL_COT = 86400
_TTL_WORLDBANK = 86400

_HTTP_TIMEOUT = 8.0
_MAX_RESPONSE_BYTES = 2_000_000
_MAX_CALENDAR_ROWS = 40
_MAX_COT_ROWS = 1


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

class _Cache:
    def __init__(self):
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, ttl: float):
        hit = self._data.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        return None

    def put(self, key: str, value: Any):
        self._data[key] = (time.monotonic(), value)


# Shared cache across calls so a Brain replay does not re-fetch per bar.
_GLOBAL_CACHE = _Cache()


def _fetch_json(url: str) -> Any | None:
    """GET + JSON parse, bounded. Returns None on any failure (fail-open)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "hedgefund-brain/0.1"})
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            body = resp.read(_MAX_RESPONSE_BYTES)
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - fail-open
        return None


# ---------------------------------------------------------------------------
# Provider: economic calendar (agent 04)
# ---------------------------------------------------------------------------

def fetch_events(currency: str = "USD", cache: _Cache | None = None) -> list[dict]:
    """Return a list of events shaped for agent_04.

    Source: FXMacroData free-tier calendar (keyless, USD free). Falls back to
    [] on any failure. Events carry impact/time/date keys agent_04 expects.
    """
    c = cache or _GLOBAL_CACHE
    key = f"calendar:{currency}"
    cached = c.get(key, _TTL_CALENDAR)
    if cached is not None:
        return cached

    data = _fetch_json(f"{FXMACRODATA_CALENDAR}/{currency.lower()}?limit={_MAX_CALENDAR_ROWS}")
    events: list[dict] = []
    if isinstance(data, dict):
        rows = data.get("data")
        if isinstance(rows, list):
            for row in rows[: _MAX_CALENDAR_ROWS]:
                if not isinstance(row, dict):
                    continue
                events.append({
                    "impact": str(row.get("event_importance", "low")).lower(),
                    "time": str(row.get("announcement_datetime_utc") or ""),
                    "date": str(row.get("date") or ""),
                    "title": str(row.get("name") or row.get("release") or ""),
                })
    c.put(key, events)
    return events


# ---------------------------------------------------------------------------
# Provider: sentiment / positioning (agent 05)
# ---------------------------------------------------------------------------

def fetch_sentiment(currencies: list[str], cache: _Cache | None = None) -> dict:
    """Return {currency: {"sentiment": float}} from CFTC COT z-scores.

    Source: FXMacroData COT (keyless, USD free). z-score is a standardized
    net positioning measure; we clamp to [-1, 1] as a sentiment proxy.
    """
    c = cache or _GLOBAL_CACHE
    out: dict = {}
    for currency in currencies:
        cur = currency.upper()
        key = f"cot:{cur}"
        cached = c.get(key, _TTL_COT)
        if cached is None:
            data = _fetch_json(f"{FXMACRODATA_COT}/{cur.lower()}")
            cached = {}
            if isinstance(data, dict):
                rows = data.get("data")
                if isinstance(rows, list) and rows:
                    row = rows[0]
                    z = row.get("noncommercial_net_zscore")
                    if isinstance(z, (int, float)):
                        cached = {"sentiment": max(-1.0, min(1.0, float(z)))}
            c.put(key, cached)
        if cached:
            out[f"cot_{cur}"] = cached
    return out


# ---------------------------------------------------------------------------
# Provider: fundamentals (agent 06)
# ---------------------------------------------------------------------------

def fetch_fundamentals(currency: str = "USD", cache: _Cache | None = None) -> dict:
    """Return fundamental_data shaped for agent_06 (World Bank, keyless).

    Latest non-null year per indicator is used (annual data lags). Any
    indicator unavailable for the country is omitted; agent_06 scores only
    the fields present and stays fail-open.
    """
    c = cache or _GLOBAL_CACHE
    country = CURRENCY_COUNTRY.get(currency.upper(), "US")
    key = f"wb:{country}"
    cached = c.get(key, _TTL_WORLDBANK)
    if cached is not None:
        return cached

    out: dict = {}
    for field, ind in WORLD_BANK_INDICATORS.items():
        url = f"{WORLD_BANK_URL}/{country}/indicator/{ind}?format=json&per_page=5"
        data = _fetch_json(url)
        if not isinstance(data, list) or len(data) < 2:
            continue
        rows = data[1]
        if not isinstance(rows, list):
            continue
        value = None
        for row in rows:
            if isinstance(row, dict) and row.get("value") is not None:
                value = row.get("value")
                break
        if value is not None:
            try:
                out[field] = float(value)
            except (TypeError, ValueError):
                continue
    c.put(key, out)
    return out


# ---------------------------------------------------------------------------
# Convenience: build the full context additions for a symbol
# ---------------------------------------------------------------------------

def symbol_to_currencies(symbol: str) -> list[str]:
    """Map a broker symbol (EURUSD, XAUUSD) to component currencies."""
    s = str(symbol).upper()
    known = ["EUR", "GBP", "JPY", "CAD", "AUD", "NZD", "CHF", "XAU", "XAG"]
    found = [cur for cur in known if cur in s]
    if "USD" in s and "XAU" not in s and "XAG" not in s:
        found.append("USD")
    if not found:
        found = ["USD"]
    return list(dict.fromkeys(found))
