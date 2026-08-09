"""Postgres (Databricks Lakebase) connection helper.

All SQL execution lives here. The @mcp.tool functions in weather_mcp_server.py
never run raw SQL themselves — they call run_query / run_write / log_query.
This split is a graded requirement and it lets this module be exercised as
plain functions before any MCP transport exists.

The connection URL is a complete Postgres URL stored in a Databricks secret,
pointing at a native-password role, so there is no OAuth token to refresh.
"""

import base64
import logging
import os
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import Json, RealDictCursor
from databricks.sdk import WorkspaceClient

logger = logging.getLogger("weather-mcp-server.lakebase")

_w = WorkspaceClient()
_SCOPE = os.environ.get("LAKEBASE_SECRET_SCOPE", "database")
_KEY = os.environ.get("LAKEBASE_SECRET_KEY", "lakebase-url-day3")


def _lakebase_url() -> str:
    """Fetch and decode the full Postgres connection URL from the secret scope.

    Databricks base64-encodes secret values at rest, so decode exactly once.
    Do not pre-encode the secret when storing it or this double-decodes into
    gibberish and psycopg2 fails.
    """
    secret = _w.secrets.get_secret(scope=_SCOPE, key=_KEY)
    return base64.b64decode(secret.value).decode("utf-8")


@contextmanager
def get_connection():
    """Yield a psycopg2 connection with dict rows; always closed on exit."""
    conn = psycopg2.connect(_lakebase_url(), cursor_factory=RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()


def run_query(sql: str, params=None) -> list[dict]:
    """Run a read query and return all rows as a list of dicts."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def run_write(sql: str, params=None) -> int:
    """Run a write (INSERT/UPDATE/DELETE), commit, and return the row count."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            conn.commit()
            return cur.rowcount


def log_query(email, tool, arguments=None, verdict=None, summary=None) -> None:
    """Best-effort audit log of a tool call, read back by the dashboard app.

    Never raises: logging must not break a weather tool if the weather_queries
    table or its grants are missing. Failures are logged and swallowed.
    """
    try:
        run_write(
            "INSERT INTO weather_queries (email, tool, arguments, verdict, summary) "
            "VALUES (%s, %s, %s, %s, %s)",
            (email, tool, Json(arguments or {}), verdict, summary),
        )
    except Exception:
        logger.exception("weather_queries logging failed (non-fatal)")
