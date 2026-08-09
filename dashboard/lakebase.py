"""Postgres (Databricks Lakebase) read helper for the dashboard app.

Same connection pattern as mcp_server/lakebase.py — a complete Postgres URL
stored plain in a Databricks secret, base64-decoded once. The dashboard only
reads, but the full helper is kept here so the app is a self-contained
Databricks App with no cross-app imports.
"""

import base64
import logging
import os
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor
from databricks.sdk import WorkspaceClient

logger = logging.getLogger("weather-dashboard.lakebase")

_w = WorkspaceClient()
_SCOPE = os.environ.get("LAKEBASE_SECRET_SCOPE", "database")
_KEY = os.environ.get("LAKEBASE_SECRET_KEY", "lakebase-url-day3")


def _lakebase_url() -> str:
    """Fetch and decode the full Postgres connection URL from the secret scope."""
    secret = _w.secrets.get_secret(scope=_SCOPE, key=_KEY)
    return base64.b64decode(secret.value).decode("utf-8")


@contextmanager
def get_connection():
    conn = psycopg2.connect(_lakebase_url(), cursor_factory=RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()


def run_query(sql: str, params=None) -> list[dict]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
