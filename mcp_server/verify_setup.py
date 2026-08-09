# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "5"
# ///
# MAGIC %md
# MAGIC # Weather MCP — setup verification
# MAGIC
# MAGIC Run this in the Day 3 workspace **before deploying the app**. It checks the
# MAGIC three things that fail independently:
# MAGIC
# MAGIC 1. **Secret** — the Lakebase URL decodes to a valid `postgresql://` string.
# MAGIC 2. **Database** — the role can connect and read `saved_locations`.
# MAGIC 3. **Adapter** — `weather_client` returns clean dicts from Open-Meteo.
# MAGIC
# MAGIC This notebook lives in `mcp_server/`, so `import weather_client` / `import lakebase`
# MAGIC resolve as siblings. **Delete the workspace copy when you're done** — it is only a
# MAGIC pre-flight check, not part of the deployed app.

# COMMAND ----------

# Make sibling modules importable regardless of the notebook's working directory.
import os
import sys

_here = os.path.dirname(os.path.abspath("__file__")) if "__file__" not in globals() else os.path.dirname(__file__)
if _here not in sys.path:
    sys.path.insert(0, _here)
# Fallback: also add the current working directory.
if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())

print("sys.path[:3]:", sys.path[:3])

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Secret decode round-trip
# MAGIC Stored plain, base64-encoded by Databricks at rest, decoded once. If this shows
# MAGIC gibberish instead of a host, the secret was double-encoded — store it plain.

# COMMAND ----------

import base64

from databricks.sdk import WorkspaceClient

SCOPE = os.environ.get("LAKEBASE_SECRET_SCOPE", "database")
KEY = os.environ.get("LAKEBASE_SECRET_KEY", "lakebase-url-day3")

url = base64.b64decode(
    WorkspaceClient().secrets.get_secret(scope=SCOPE, key=KEY).value
).decode("utf-8")

assert url.startswith("postgresql://"), f"double-encoded or wrong: {url[:40]!r}"
print("decoded OK — host:", url.split("@")[1])   # host only, password hidden

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Database connectivity
# MAGIC Uses `lakebase.py` exactly as the deployed app does. `(0,)`-style counts mean the
# MAGIC secret + grants are correct and everything downstream is just code.

# COMMAND ----------

import lakebase

print("saved_locations rows:", lakebase.run_query("select count(*) as n from saved_locations")[0]["n"])

# weather_queries is optional (dashboard audit log). Skip cleanly if not created yet.
try:
    print("weather_queries rows:", lakebase.run_query("select count(*) as n from weather_queries")[0]["n"])
except Exception as exc:
    print("weather_queries not ready (fine until you deploy the dashboard):", exc)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Adapter as plain functions
# MAGIC No MCP transport involved — if these return clean dicts, the MCP layer is a thin
# MAGIC wrapper over working code. The last call should return an `{"error": ...}` dict,
# MAGIC not raise.

# COMMAND ----------

from weather_client import get_current, get_daily_forecast, resolve_location

print("resolve Chicago :", resolve_location("Chicago"))
print("current Chicago :", get_current("Chicago"))
print("forecast Austin :", get_daily_forecast("Austin", 3))
print("bad location    :", resolve_location("Xyzzyville"))   # expect {"error": ...}

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Derived-judgment logic
# MAGIC Confirms `assess_outdoor_conditions` returns a verdict + factors, not raw numbers.

# COMMAND ----------

from weather_mcp_server import _assess

for city in ["Seattle", "Phoenix"]:
    r = _assess(city, day_offset=1)
    print(f"{city}: verdict={r.get('verdict')} | factors={r.get('factors')}")

# COMMAND ----------

# MAGIC %md
# MAGIC All green? Deploy `mcp_server/` as an app named `mcp-weather`, hit `health_check`,
# MAGIC then register it in AI Gateway. **Delete this notebook from the workspace now.**