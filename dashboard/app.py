"""Weather queries dashboard — a small Flask app (Databricks App #2).

Reads the weather_queries audit table that the MCP server writes to and shows
the most recent agent tool calls. Read-only; all SQL lives in lakebase.py.
This mirrors the Day 3 dashboard/ app that pairs with the MCP server.
"""

import json
import logging
import os

from flask import Flask, render_template

import lakebase

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("weather-dashboard")

app = Flask(__name__)


@app.template_filter("pretty_args")
def pretty_args(value) -> str:
    """Render a JSONB arguments column compactly for the table."""
    if value is None:
        return ""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return value
    return ", ".join(f"{k}={v}" for k, v in value.items())


@app.route("/")
def index():
    try:
        rows = lakebase.run_query(
            "SELECT created_at, email, tool, arguments, verdict, summary "
            "FROM weather_queries ORDER BY created_at DESC LIMIT 100"
        )
        error = None
    except Exception as exc:
        logger.exception("dashboard query failed")
        rows, error = [], str(exc)
    return render_template("index.html", rows=rows, error=error)


@app.route("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    port = int(os.getenv("DATABRICKS_APP_PORT", os.getenv("PORT", "8000")))
    app.run(host="0.0.0.0", port=port)
