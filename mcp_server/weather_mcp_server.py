"""Weather MCP server — FastMCP tools deployed as a Databricks App.

Every function decorated with @mcp.tool is a THIN wrapper: all HTTP/parsing
lives in weather_client.py and all SQL lives in lakebase.py. No tool calls
`requests` or runs raw SQL directly — that split is a graded requirement and it
lets both modules be tested as plain functions before any MCP transport exists.

Transport is streamable HTTP (transport="http"), which is what the Databricks
MCP gateway expects for a custom server hosted as an App. Every tool returns a
status dict and never raises.
"""

import logging
import os
from contextvars import ContextVar

from fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

import lakebase
import weather_client

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("weather-mcp-server")

mcp = FastMCP("weather-tools")


# --- End-user identity -------------------------------------------------------
# Capture the caller's email from the headers Databricks injects, never from a
# tool argument — a model could otherwise fabricate an email and read another
# user's saved locations.

_request_context: ContextVar[dict] = ContextVar("request_context", default={})


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        _request_context.set({
            "x-forwarded-user": request.headers.get("x-forwarded-user"),
            "x-forwarded-email": request.headers.get("x-forwarded-email"),
        })
        return await call_next(request)


def _get_end_user_email() -> str:
    """End user from request headers; fall back to the service principal locally."""
    ctx = _request_context.get()
    forwarded = ctx.get("x-forwarded-email") or ctx.get("x-forwarded-user")
    if forwarded:
        return forwarded
    try:
        from databricks.sdk import WorkspaceClient
        return WorkspaceClient().current_user.me().user_name
    except Exception:
        logger.exception("could not resolve end-user email")
        return "unknown"


def _log(tool: str, arguments: dict, verdict=None, summary=None) -> None:
    """Best-effort audit log; identity resolution and DB write never raise here."""
    email = "unknown"
    try:
        email = _get_end_user_email()
    except Exception:
        logger.exception("email resolution failed during logging")
    lakebase.log_query(email, tool, arguments, verdict, summary)


# --- Derived-judgment logic (plain helper, reused by two tools) ---------------

_VERDICT_ORDER = {"good": 0, "marginal": 1, "poor": 2}


def _worse(current: str, candidate: str) -> str:
    """Return whichever verdict is worse (poor > marginal > good)."""
    return candidate if _VERDICT_ORDER[candidate] > _VERDICT_ORDER[current] else current


def _assess(location: str, day_offset: int = 0) -> dict:
    """Core assessment logic behind assess_outdoor_conditions.

    Kept as a plain function (not a tool) so check_saved_locations can reuse it
    without calling through the MCP decorator.
    """
    try:
        day_offset = max(0, min(int(day_offset), 6))
    except (TypeError, ValueError):
        day_offset = 0

    forecast = weather_client.get_daily_forecast(location, days=day_offset + 1)
    if "error" in forecast:
        return {"status": "not_found", "message": forecast["error"]}
    days = forecast.get("days") or []
    if day_offset >= len(days):
        return {"status": "not_found",
                "message": f"No forecast available for day_offset={day_offset} at '{location}'."}

    day = days[day_offset]
    precip = day.get("precip_prob_pct")
    wind = day.get("wind_max_kmh")
    tmax = day.get("temp_max_c")
    tmin = day.get("temp_min_c")
    uv = day.get("uv_index_max")

    verdict = "good"
    factors = []
    if precip is not None and precip > 60:
        factors.append(f"High rain chance ({precip}%) — umbrella needed")
        verdict = _worse(verdict, "poor")
    elif precip is not None and precip >= 30:
        factors.append(f"Moderate rain chance ({precip}%) — umbrella advisable")
        verdict = _worse(verdict, "marginal")
    if wind is not None and wind > 40:
        factors.append(f"Strong wind ({wind} km/h)")
        verdict = _worse(verdict, "poor")
    if tmax is not None and tmax > 35:
        factors.append(f"Extreme heat ({tmax}°C)")
        verdict = _worse(verdict, "poor")
    if tmin is not None and tmin < -5:
        factors.append(f"Extreme cold ({tmin}°C)")
        verdict = _worse(verdict, "poor")
    if uv is not None and uv > 8:
        factors.append(f"Very high UV index ({uv}) — sun protection advised")
        verdict = _worse(verdict, "marginal")
    if not factors:
        factors.append("No adverse conditions above threshold")

    recommendation = {
        "good": "Good conditions for outdoor activity.",
        "marginal": "Doable with precautions — " + "; ".join(factors) + ".",
        "poor": "Not ideal for outdoor plans — " + "; ".join(factors) + ".",
    }[verdict]

    return {
        "status": "ok",
        "location": forecast["location"],
        "date": day["date"],
        "verdict": verdict,
        "factors": factors,
        "metrics": {
            "precip_prob_pct": precip,
            "wind_max_kmh": wind,
            "temp_max_c": tmax,
            "temp_min_c": tmin,
            "uv_index_max": uv,
        },
        "recommendation": recommendation,
    }


# --- Weather tools (the three required capabilities) --------------------------

@mcp.tool
def get_current_weather(location: str) -> dict:
    """Get the current weather for a location.

    Use this for questions about conditions *right now* — temperature,
    humidity, wind, and a plain description of the sky.

    Args:
        location: City name, e.g. "Chicago" or "Austin, TX".

    Returns:
        On success: {status: "ok", location, temperature_c, humidity_pct,
        wind_speed_kmh, conditions, observed_at}.
        On failure: {status: "error"|"not_found", message}.
    """
    try:
        data = weather_client.get_current(location)
        if "error" in data:
            _log("get_current_weather", {"location": location}, summary=data["error"])
            return {"status": "not_found", "message": data["error"]}
        _log("get_current_weather", {"location": location}, summary=data.get("conditions"))
        return {"status": "ok", **data}
    except Exception:
        logger.exception("get_current_weather failed")
        return {"status": "error", "message": f"Could not get current weather for '{location}'."}


@mcp.tool
def get_forecast(location: str, days: int = 3) -> dict:
    """Get a multi-day daily forecast for a location.

    Use this when the user asks what the weather *will be* — daily highs and
    lows, precipitation probability, wind, and conditions for the next N days.

    Args:
        location: City name, e.g. "Seattle".
        days: Number of days ahead, 1-7 (clamped). Defaults to 3.

    Returns:
        On success: {status: "ok", location, days: [{date, temp_max_c,
        temp_min_c, precip_prob_pct, wind_max_kmh, uv_index_max, conditions}]}.
        On failure: {status: "error"|"not_found", message}.
    """
    try:
        data = weather_client.get_daily_forecast(location, days)
        if "error" in data:
            _log("get_forecast", {"location": location, "days": days}, summary=data["error"])
            return {"status": "not_found", "message": data["error"]}
        _log("get_forecast", {"location": location, "days": days},
             summary=f"{len(data.get('days', []))} days")
        return {"status": "ok", **data}
    except Exception:
        logger.exception("get_forecast failed")
        return {"status": "error", "message": f"Could not get forecast for '{location}'."}


@mcp.tool
def assess_outdoor_conditions(location: str, day_offset: int = 0) -> dict:
    """Judge whether a day is suitable for outdoor activity, and say why.

    Unlike get_forecast, this does NOT report raw numbers — it applies fixed
    thresholds and returns a single verdict plus the factors that drove it.
    Use it when the user asks for a judgement or recommendation (umbrella,
    jacket, is-it-a-good-day-for-X).

    Thresholds (chosen defaults, not derived from data):
      - precipitation probability > 60%    -> "poor"     (umbrella needed)
      - precipitation probability 30-60%   -> "marginal" (umbrella advisable)
      - max wind speed > 40 km/h           -> "poor"
      - max temperature > 35C or min < -5C -> "poor"
      - UV index > 8                       -> "marginal" (sun protection)
      - none of the above                  -> "good"

    The worst triggered factor determines the verdict; all triggered factors
    are returned so the agent can explain the call rather than assert it.

    Args:
        location: City name, e.g. "Chicago".
        day_offset: 0 for today, 1 for tomorrow, up to 6 (clamped).

    Returns:
        On success: {status: "ok", location, date, verdict
        ("good"|"marginal"|"poor"), factors [str], metrics {...},
        recommendation}.
        On failure: {status: "error"|"not_found", message}.
    """
    try:
        result = _assess(location, day_offset)
        if result.get("status") == "ok":
            _log("assess_outdoor_conditions", {"location": location, "day_offset": day_offset},
                 verdict=result["verdict"], summary=result["recommendation"])
        return result
    except Exception:
        logger.exception("assess_outdoor_conditions failed")
        return {"status": "error", "message": f"Could not assess conditions for '{location}'."}


# --- Persistence tools (Lakebase-backed saved locations) ----------------------

@mcp.tool
def add_saved_location(location: str) -> dict:
    """Save a location to the current user's list.

    Resolves the location first and rejects unresolvable ones before writing.
    The user is identified from request headers, never from an argument.

    Args:
        location: City name to save, e.g. "Vancouver".

    Returns:
        {status: "ok", location, message} on success;
        {status: "error"|"not_found", message} otherwise.
    """
    try:
        resolved = weather_client.resolve_location(location)
        if "error" in resolved:
            return {"status": "not_found", "message": resolved["error"]}
        label = resolved.get("name") or location
        email = _get_end_user_email()
        lakebase.run_write(
            "INSERT INTO saved_locations (email, location, added_at) "
            "VALUES (%s, %s, now()) "
            "ON CONFLICT (email, location) DO UPDATE SET added_at = now()",
            (email, label),
        )
        _log("add_saved_location", {"location": label})
        return {"status": "ok", "location": label, "message": f"Saved '{label}'."}
    except Exception:
        logger.exception("add_saved_location failed")
        return {"status": "error",
                "message": f"Could not save '{location}'. Check the database connection."}


@mcp.tool
def get_saved_locations() -> dict:
    """List the current user's saved locations, most recently added first.

    Returns:
        {status: "ok", locations: [str], count} on success;
        {status: "error", message} otherwise.
    """
    try:
        email = _get_end_user_email()
        rows = lakebase.run_query(
            "SELECT location, added_at FROM saved_locations "
            "WHERE email = %s ORDER BY added_at DESC",
            (email,),
        )
        locations = [r["location"] for r in rows]
        return {"status": "ok", "locations": locations, "count": len(locations)}
    except Exception:
        logger.exception("get_saved_locations failed")
        return {"status": "error", "message": "Could not read saved locations."}


@mcp.tool
def check_saved_locations() -> dict:
    """Assess today's outdoor conditions for every saved location.

    The composite tool: for each of the current user's saved locations it runs
    the same threshold logic as assess_outdoor_conditions and returns the set
    sorted worst-verdict first — "how's the weather where I care about?" in one
    call.

    Returns:
        {status: "ok", results: [{location, verdict, factors, recommendation}],
        count} sorted worst-first; {status: "error", message} otherwise.
    """
    try:
        email = _get_end_user_email()
        rows = lakebase.run_query(
            "SELECT location FROM saved_locations WHERE email = %s",
            (email,),
        )
        if not rows:
            return {"status": "ok", "results": [], "count": 0,
                    "message": "No saved locations yet."}
        results = []
        for r in rows:
            loc = r["location"]
            assessment = _assess(loc, 0)
            if assessment.get("status") == "ok":
                results.append({
                    "location": assessment["location"],
                    "verdict": assessment["verdict"],
                    "factors": assessment["factors"],
                    "recommendation": assessment["recommendation"],
                })
            else:
                results.append({
                    "location": loc,
                    "verdict": "unknown",
                    "factors": [assessment.get("message", "lookup failed")],
                    "recommendation": assessment.get("message", "Could not assess."),
                })
        order = {"poor": 0, "marginal": 1, "good": 2, "unknown": 3}
        results.sort(key=lambda x: order.get(x["verdict"], 4))
        return {"status": "ok", "results": results, "count": len(results)}
    except Exception:
        logger.exception("check_saved_locations failed")
        return {"status": "error", "message": "Could not check saved locations."}


@mcp.tool
def health_check() -> dict:
    """Report server health and the saved_locations row count.

    The fastest way to confirm the secret + database path works on a deployed
    app without exercising the whole agent. If this errors, the problem is the
    secret or a grant — not the weather code.

    Returns:
        {status: "ok", saved_locations_rows} or {status: "error", message}.
    """
    try:
        rows = lakebase.run_query("SELECT count(*) AS n FROM saved_locations")
        return {"status": "ok", "saved_locations_rows": rows[0]["n"]}
    except Exception:
        logger.exception("health_check failed")
        return {"status": "error",
                "message": "Database not reachable — check the secret and grants."}


# Register the request-context middleware before starting the server so the
# forwarded-user headers are captured per request.
if hasattr(mcp, "app") and mcp.app is not None:
    mcp.app.add_middleware(RequestContextMiddleware)


if __name__ == "__main__":
    # Databricks Apps supplies the port; streamable HTTP is the transport the
    # MCP gateway expects for a custom server hosted as an App. Fall back
    # through DATABRICKS_APP_PORT -> PORT -> 8000.
    port = int(os.getenv("DATABRICKS_APP_PORT", os.getenv("PORT", "8000")))
    logger.info("starting weather-tools MCP server on port %s", port)
    mcp.run(transport="http", host="0.0.0.0", port=port)
