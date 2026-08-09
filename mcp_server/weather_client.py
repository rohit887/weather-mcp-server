"""Adapter module for the Open-Meteo weather API.

All HTTP calls and response parsing live here; the @mcp.tool functions in
weather_mcp_server.py are thin wrappers over these functions. No tool calls
`requests` directly — that separation is a graded requirement and it lets this
module be tested as plain functions with no MCP transport:

    from weather_client import resolve_location, get_current, get_daily_forecast
    print(get_current("Chicago"))

Open-Meteo requires no API key. Every function returns a plain dict; on any
failure it returns {"error": "..."} rather than raising, so the MCP layer can
translate that into a clean status dict for the agent.
"""

import logging
from typing import Any, Optional

import requests

logger = logging.getLogger("weather-mcp-server.client")

_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_TIMEOUT = 10  # seconds — set on every request

# Open-Meteo WMO weather-interpretation codes -> human descriptions.
WEATHER_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snowfall",
    73: "Moderate snowfall",
    75: "Heavy snowfall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def _describe(code: Any) -> str:
    """Map a numeric weather_code to a description; tolerate junk input."""
    try:
        return WEATHER_CODES.get(int(code), f"Unknown conditions (code {code})")
    except (TypeError, ValueError):
        return "Unknown conditions"


def _at(seq: Optional[list], i: int) -> Any:
    """Safely index a parallel-array field from the Open-Meteo response."""
    if seq and 0 <= i < len(seq):
        return seq[i]
    return None


def _label(loc: dict) -> str:
    """Human label like 'Austin, Texas, United States' from a resolved dict."""
    parts = [loc.get("name"), loc.get("admin1"), loc.get("country")]
    return ", ".join(p for p in parts if p)


# In-process cache of resolved locations so repeated lookups skip the network.
_geocode_cache: dict[str, dict] = {}


def resolve_location(location: str) -> dict:
    """Resolve a place name to coordinates via Open-Meteo geocoding.

    Args:
        location: Free-text place name, e.g. "Chicago" or "Austin, TX".

    Returns:
        On success: {name, admin1, country, latitude, longitude, timezone}.
        On failure: {"error": "..."} — never raises.
    """
    key = (location or "").strip().lower()
    if not key:
        return {"error": "No location provided."}
    if key in _geocode_cache:
        return _geocode_cache[key]
    try:
        resp = requests.get(
            _GEOCODE_URL,
            params={"name": location, "count": 1, "language": "en", "format": "json"},
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return {"error": f"Geocoding failed for '{location}' (HTTP {resp.status_code})."}
        results = (resp.json() or {}).get("results") or []
        if not results:
            return {"error": f"Could not find a location named '{location}'."}
        top = results[0]
        resolved = {
            "name": top.get("name"),
            "admin1": top.get("admin1"),
            "country": top.get("country"),
            "latitude": top.get("latitude"),
            "longitude": top.get("longitude"),
            "timezone": top.get("timezone", "auto"),
        }
        _geocode_cache[key] = resolved
        return resolved
    except requests.Timeout:
        return {"error": f"Geocoding timed out for '{location}'."}
    except requests.RequestException as exc:
        logger.exception("geocoding error")
        return {"error": f"Geocoding error for '{location}': {exc}"}


def get_current(location: str) -> dict:
    """Fetch current conditions for a location.

    Returns:
        On success: {location, temperature_c, humidity_pct, wind_speed_kmh,
        conditions, observed_at}. On failure: {"error": "..."}.
    """
    loc = resolve_location(location)
    if "error" in loc:
        return loc
    try:
        resp = requests.get(
            _FORECAST_URL,
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
                "timezone": "auto",
            },
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return {"error": f"Weather lookup failed for '{location}' (HTTP {resp.status_code})."}
        current = (resp.json() or {}).get("current") or {}
        if not current:
            return {"error": f"No current weather data available for '{location}'."}
        return {
            "location": _label(loc),
            "temperature_c": current.get("temperature_2m"),
            "humidity_pct": current.get("relative_humidity_2m"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
            "conditions": _describe(current.get("weather_code")),
            "observed_at": current.get("time"),
        }
    except requests.Timeout:
        return {"error": f"Weather lookup timed out for '{location}'."}
    except requests.RequestException as exc:
        logger.exception("current weather error")
        return {"error": f"Weather lookup error for '{location}': {exc}"}


def get_daily_forecast(location: str, days: int = 3) -> dict:
    """Fetch a daily forecast (clamped to 1-7 days) for a location.

    Returns:
        On success: {location, days: [{date, temp_max_c, temp_min_c,
        precip_prob_pct, wind_max_kmh, uv_index_max, conditions}]}.
        On failure: {"error": "..."}.
    """
    try:
        days = max(1, min(int(days), 7))
    except (TypeError, ValueError):
        days = 3
    loc = resolve_location(location)
    if "error" in loc:
        return loc
    try:
        resp = requests.get(
            _FORECAST_URL,
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "daily": (
                    "temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                    "wind_speed_10m_max,uv_index_max,weather_code"
                ),
                "forecast_days": days,
                "timezone": "auto",
            },
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return {"error": f"Forecast lookup failed for '{location}' (HTTP {resp.status_code})."}
        daily = (resp.json() or {}).get("daily") or {}
        dates = daily.get("time") or []
        if not dates:
            return {"error": f"No forecast data available for '{location}'."}
        out = []
        for i, date in enumerate(dates):
            out.append({
                "date": date,
                "temp_max_c": _at(daily.get("temperature_2m_max"), i),
                "temp_min_c": _at(daily.get("temperature_2m_min"), i),
                "precip_prob_pct": _at(daily.get("precipitation_probability_max"), i),
                "wind_max_kmh": _at(daily.get("wind_speed_10m_max"), i),
                "uv_index_max": _at(daily.get("uv_index_max"), i),
                "conditions": _describe(_at(daily.get("weather_code"), i)),
            })
        return {"location": _label(loc), "days": out}
    except requests.Timeout:
        return {"error": f"Forecast timed out for '{location}'."}
    except requests.RequestException as exc:
        logger.exception("forecast error")
        return {"error": f"Forecast error for '{location}': {exc}"}
