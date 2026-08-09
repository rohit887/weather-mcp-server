# Claude Code Brief — Weather MCP Server + Agent (Day 3)

Mirrors the `EcZachly/databricks-lakebase-app-day-3` reference: a FastMCP server
plus a thin adapter module, deployed as a Databricks App, wired to an agent.

Paste the **Prompt** section into Claude Code from inside an empty repo.
Everything before and after it is for you.

---

## Requirements coverage

Every item from the assignment's checklist, and where it is met.

| Requirement | Where |
|---|---|
| FastMCP server, `@mcp.tool` decorators, streamable-HTTP | `weather_mcp_server.py` |
| Separate adapter module — no `requests` inside tools | `weather_client.py` |
| Secrets pattern | `lakebase.py` — connection URL in a Databricks secret |
| `requirements.txt` + `app.yaml`, own Databricks App | Both present; app named `mcp-weather` |
| Minimum 3 tools: current, forecast, derived judgment | `get_current_weather`, `get_forecast`, `assess_outdoor_conditions` |
| Agent registered against the MCP server | AI Gateway → MCPs, then Agent Bricks (or AI Playground) |
| Clear system prompt with guardrails | Section 4 below |
| README with API choice, tools, setup | `README.md` |
| 3 demonstrated Q&A with tool calls | Section 5 below |
| Docstrings with Args/Returns | Enforced in the prompt |
| Clean errors, not stack traces | Status-dict convention, enforced in the prompt |
| Prediction tool applies real logic | Thresholds documented in the docstring |

**On Lakebase:** the assignment's checklist does not require it — the three mandated
tools are stateless. It is included here deliberately, mirroring the reference repo's
watchlist, because it adds a **write** tool (the stateless three have none), exercises
the Databricks secrets pattern that a keyless API would otherwise let you skip, and is
the same connection pattern the capstone needs. Build the three required tools first;
add persistence once they work end to end.

### Lakebase setup (do before deploying)

This assignment uses a **separate Lakebase database** from the Day 2 weather RAG work,
with its own role. Only the secret scope is shared.

The pattern: a complete Postgres connection URL in a Databricks secret. No OAuth,
no token expiry, and the same code works in notebooks and apps.

#### Steps

1. **Create the role.** Lakebase → your Day 3 project → Roles & Databases → Add role →
   **password auth**. Name it `student-3`. Copy the password — shown once only.

2. **Get the host** from the project's Connection details page. It differs from the
   Day 2 project's host, so do not reuse the old one.

3. **Store the URL** under a new key in the existing `database` scope:

```bash
databricks secrets put-secret database lakebase-url-day3 \
  --string-value 'postgresql://student-3:<PASSWORD>@<HOST>:5432/databricks_postgres?sslmode=require'
```

**Store it plain — do not base64-encode it yourself.** Databricks encodes secrets at
rest and the code decodes once. Pre-encoding produces double-base64 and psycopg2 fails
on the resulting gibberish.

4. **Create the table and grants** in the Day 3 project's SQL editor:

```sql
CREATE TABLE IF NOT EXISTS saved_locations (
    email    TEXT NOT NULL,
    location TEXT NOT NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (email, location)
);

GRANT CONNECT ON DATABASE databricks_postgres TO "student-3";
GRANT USAGE ON SCHEMA public TO "student-3";
GRANT SELECT, INSERT, UPDATE, DELETE ON saved_locations TO "student-3";
```

No sequence grant is needed — the primary key is composite, not `BIGSERIAL`.

5. **Secret scope ACL** — already in place from Day 2, since ACLs are scope-level and
   cover every key in the scope. Verify:

```bash
databricks secrets list-acls database        # expect: users = READ
```

If it is missing: `databricks secrets put-acl database users READ`. Grant to the
**`users` group**, not the service principal UUID — apps run as an SP with no secret
access by default, and granting to `users` covers all workspace users and their SPs.

#### Verify before deploying

```python
import base64, psycopg2
from databricks.sdk import WorkspaceClient

url = base64.b64decode(
    WorkspaceClient().secrets.get_secret(scope="database", key="lakebase-url-day3").value
).decode()
assert url.startswith("postgresql://"), f"double-encoded or wrong: {url[:40]!r}"
print("decoded OK:", url.split("@")[1])      # host only, password hidden

with psycopg2.connect(url) as c, c.cursor() as cur:
    cur.execute("select count(*) from saved_locations")
    print("db OK", cur.fetchone())
```

`(0,)` means everything downstream is just code.

#### Traps, all previously hit on Day 2

- **Double base64** → store plain, decode once
- **Missing secret ACL** → `secret-scopes.secrets/get permission denied`
- **`app.yaml` `valueFrom` / `secrets:` resources** → needs brittle per-SP ACLs; fetch
  the secret in code via the SDK instead, with only scope and key names in `app.yaml`
- **Missing `import os`** → `NameError` at startup

---

## Before you run it

### 1. Check Agent Bricks availability — do this first

The assignment requires an Agent Bricks agent. Free Edition does not support
Knowledge Assistant, and other components are uncertain.

Look for **Agents → Agent Bricks** in the workspace sidebar.

| Found | Path |
|---|---|
| ✅ Available | Create agent → Custom LLM → add your MCP server as a tool |
| ❌ Missing | Use the **AI Playground** instead — it can attach a registered MCP server and produces the same tool-calling screenshots. Note the substitution in your README. |

Resolve this now. It is the only piece that could block submission.

### 2. Free an app slot

You get 3 apps. This assignment needs 1 (the dashboard is optional stretch —
skip it). Delete a submitted app if you are at the limit.

### 3. Pick the API

| | Key? | Pro | Con |
|---|---|---|---|
| **Open-Meteo** (recommended) | No | Global, one call, no grid hop | — |
| **NWS** (`api.weather.gov`) | No | You already wrote a client on Day 2 | US-only, two-hop grid lookup |
| **WeatherAPI.com** | Yes | Exercises the secrets pattern | Extra setup |

**Recommendation: Open-Meteo.** The brief recommends it, and no key means no
secret management to debug. Layer NWS alerts in later as a stretch tool if you
want the severe-weather angle.

Note: if you pick a keyless API, the "store the key as a Databricks secret"
requirement does not apply — the brief says *if your chosen API requires a key*.
Say so explicitly in your README so it reads as a decision rather than an omission.

---

## Prompt

> Build an MCP server exposing weather tools, deployed as a Databricks App. Follow the
> structure of the `EcZachly/databricks-lakebase-app-day-3` reference repo: a FastMCP
> server with thin `@mcp.tool` functions, plus a separate adapter module holding all
> HTTP and parsing logic.
>
> ### File structure
>
> ```
> mcp_server/
> ├── app.yaml
> ├── requirements.txt
> ├── weather_mcp_server.py    # FastMCP @mcp.tool functions ONLY — thin wrappers
> ├── weather_client.py        # ALL weather HTTP calls + parsing, returns clean dicts
> ├── lakebase.py              # Postgres connection helper + run_query / run_write
> └── schema_saved_locations.sql
> README.md
> ```
>
> **Hard rule: no `requests` calls and no raw SQL inside any `@mcp.tool` function.**
> Tools call `weather_client` or `lakebase`; those modules talk to the network and the
> database. This is a graded requirement and it is also what lets both modules be tested
> as plain functions before any MCP transport exists.
>
> ### app.yaml
>
> Mirror the reference repo's structure — note the explicit `resources` block:
>
> ```yaml
> command:
>   - "python"
>   - "weather_mcp_server.py"
> resources:
>   - name: requirements
>     source:
>       path: ./requirements.txt
> env:
>   - name: LAKEBASE_SECRET_SCOPE
>     value: "database"
>   - name: LAKEBASE_SECRET_KEY
>     value: "lakebase-url-day3"
> ```
>
> Note the pattern: `env` carries **scope and key names only, never values**. The
> credential itself lives in the Databricks secret scope.
>
> Open-Meteo requires no API key, so there is no weather secret to declare.
>
> ### requirements.txt
>
> ```
> fastmcp
> requests
> psycopg2-binary
> databricks-sdk>=0.125.0
> ```
>
> ### lakebase.py — connection helper
>
> Copy this pattern exactly; it is verified working against Lakebase.
>
> ```python
> import base64, os
> from contextlib import contextmanager
> import psycopg2
> from psycopg2.extras import RealDictCursor
> from databricks.sdk import WorkspaceClient
>
> _w = WorkspaceClient()
> _SCOPE = os.environ.get("LAKEBASE_SECRET_SCOPE", "database")
> _KEY = os.environ.get("LAKEBASE_SECRET_KEY", "lakebase-url-day3")
>
> def _lakebase_url() -> str:
>     """Fetch and decode the full Postgres connection URL from the secret scope."""
>     secret = _w.secrets.get_secret(scope=_SCOPE, key=_KEY)
>     return base64.b64decode(secret.value).decode("utf-8")
>
> @contextmanager
> def get_connection():
>     conn = psycopg2.connect(_lakebase_url(), cursor_factory=RealDictCursor)
>     try:
>         yield conn
>     finally:
>         conn.close()
>
> def run_query(sql: str, params=None) -> list[dict]:
>     with get_connection() as conn:
>         with conn.cursor() as cur:
>             cur.execute(sql, params)
>             return cur.fetchall()
>
> def run_write(sql: str, params=None) -> int:
>     with get_connection() as conn:
>         with conn.cursor() as cur:
>             cur.execute(sql, params)
>             conn.commit()
>             return cur.rowcount
> ```
>
> The URL points at a native-password Postgres role, so there is no token to refresh.
> Decode the secret **once** — Databricks base64-encodes at rest; do not double-decode
> or pre-encode.
>
> Values for this project:
>
> | | |
> |---|---|
> | Host | from the Day 3 project's Connection details — **not** the Day 2 host |
> | Database | `databricks_postgres` |
> | Role | `student-3` (native password auth) |
> | Secret scope / key | `database` / `lakebase-url-day3` |
>
> ### A /health tool
>
> Add a `health_check()` tool returning the row count of `saved_locations`. It is the
> fastest way to confirm the secret-plus-database path works on a deployed app without
> exercising the whole agent. If it errors, the problem is the secret or a grant, not
> the weather code.
>
> ### weather_client.py — the adapter
>
> Backed by the Open-Meteo API. No API key required.
>
> - `https://geocoding-api.open-meteo.com/v1/search?name={city}` — resolve a place name
>   to latitude, longitude, country, and timezone. Cache resolutions in-process so
>   repeated lookups do not re-hit the network.
> - `https://api.open-meteo.com/v1/forecast` — current conditions and daily forecast.
>   Request `current=temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code`
>   and `daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max,uv_index_max,weather_code`.
>
> Requirements:
> - Every function returns a plain dict — never a raw `requests.Response`
> - Map Open-Meteo numeric `weather_code` values to human descriptions via a lookup dict
> - On an unresolvable location, return `{"error": "..."}` with a clear message; do not raise
> - On timeout or non-200, return `{"error": "..."}` — the agent must be able to react,
>   not receive a stack trace
> - Set a sensible timeout (10s) on every request
>
> ### weather_mcp_server.py — the MCP server
>
> FastMCP. **Use these exact patterns — they are verified against a working Databricks
> Apps MCP server, and the obvious guesses are wrong:**
>
> ```python
> import os, logging
> from fastmcp import FastMCP
> import weather_client
>
> logging.basicConfig(level=logging.INFO)
> logger = logging.getLogger("weather-mcp-server")
>
> mcp = FastMCP("weather-tools")
>
> @mcp.tool                      # NO parentheses — not @mcp.tool()
> def get_current_weather(location: str) -> dict:
>     """..."""
>     return weather_client.get_current(location)
>
> if __name__ == "__main__":
>     # Databricks Apps supplies the port; streamable HTTP is the transport
>     # the MCP gateway expects for a custom server hosted as an App.
>     port = int(os.getenv("DATABRICKS_APP_PORT", os.getenv("PORT", 8000)))
>     mcp.run(transport="http", host="0.0.0.0", port=port)
> ```
>
> Note: `transport="http"`, not `"streamable-http"`. And the port falls back through
> `DATABRICKS_APP_PORT` → `PORT` → 8000.
>
> **Every tool returns a status dict and never raises.** Wrap the body in try/except,
> log with `logger.exception(...)`, and return `{"status": "error", "message": "..."}`.
> The agent must receive a readable error it can react to, not a transport-level failure.
> Where a distinct third state exists — location resolved but no data available —
> return `{"status": "not_found", ...}` so the agent can respond differently.
>
> Three tools. Each needs a docstring with Args and Returns sections — **agents select
> tools by reading docstrings**, so the boundaries between these three must be
> unambiguous to a model.
>
> **1. `get_current_weather(location: str) -> dict`**
> Temperature, conditions, humidity, wind speed for right now.
>
> **2. `get_forecast(location: str, days: int = 3) -> dict`**
> Daily highs and lows, precipitation probability, wind, conditions for the next N days.
> Clamp `days` to 1–7.
>
> **3. `assess_outdoor_conditions(location: str, day_offset: int = 0) -> dict`**
> The derived-judgment tool. This must **not** echo the API — it applies explicit
> thresholds and returns a verdict with the reasoning behind it.
>
> ```python
> def assess_outdoor_conditions(location: str, day_offset: int = 0) -> dict:
>     """Judge whether a day is suitable for outdoor activity, and say why.
>
>     Unlike get_forecast, this does not report raw numbers — it applies fixed
>     thresholds to them and returns a single verdict plus the factors that drove it.
>
>     Thresholds (chosen, not derived from data):
>       - precipitation probability > 60%      -> "poor"      (umbrella needed)
>       - precipitation probability 30-60%     -> "marginal"  (umbrella advisable)
>       - max wind speed > 40 km/h             -> "poor"
>       - max temperature > 35C or min < -5C   -> "poor"
>       - UV index > 8                         -> "marginal"  (sun protection)
>       - none of the above                    -> "good"
>
>     The worst factor determines the verdict. All triggered factors are returned
>     so the agent can explain the call rather than assert it.
>
>     Args:
>         location: City name, e.g. "Chicago" or "Austin, TX".
>         day_offset: 0 for today, 1 for tomorrow, up to 6.
>
>     Returns:
>         dict with keys: location, date, verdict ("good"|"marginal"|"poor"),
>         factors (list of triggered threshold descriptions), metrics (the raw
>         values behind the call), and recommendation (a one-line plain-English summary).
>     """
> ```
>
> ### Persistence tools — saved locations
>
> Three more tools backed by `lakebase.py`, mirroring the reference repo's
> `add_to_watchlist` / `get_watchlist` / `remove_from_watchlist`.
>
> **`add_saved_location(location: str) -> dict`** — resolve the location first (reject
> unresolvable ones before writing), then upsert:
>
> ```sql
> INSERT INTO saved_locations (email, location, added_at)
> VALUES (%s, %s, now())
> ON CONFLICT (email, location) DO UPDATE SET added_at = now()
> ```
>
> **`get_saved_locations() -> dict`** — return the caller's saved locations.
>
> **`check_saved_locations() -> dict`** — the composite tool: for every saved location,
> run `assess_outdoor_conditions` and return the set, sorted worst-verdict first. This is
> the one that shows real value — "how's the weather where I care about?" in one call.
>
> #### User identity — read it from the request, not from arguments
>
> Do **not** take `email` as a tool parameter. The model could fabricate one and read
> another user's data. Capture it from the request headers Databricks injects, using
> the middleware pattern from the reference repo:
>
> ```python
> from contextvars import ContextVar
> from starlette.middleware.base import BaseHTTPMiddleware
> from starlette.requests import Request
>
> _request_context: ContextVar[dict] = ContextVar("request_context", default={})
>
> class RequestContextMiddleware(BaseHTTPMiddleware):
>     async def dispatch(self, request: Request, call_next):
>         _request_context.set({
>             "x-forwarded-user": request.headers.get("x-forwarded-user"),
>             "x-forwarded-email": request.headers.get("x-forwarded-email"),
>         })
>         return await call_next(request)
>
> def _get_end_user_email() -> str:
>     """End user from request headers; falls back to the service principal locally."""
>     forwarded = _request_context.get().get("x-forwarded-user")
>     if forwarded:
>         return forwarded
>     from databricks.sdk import WorkspaceClient
>     return WorkspaceClient().current_user.me().user_name
> ```
>
> Register the middleware before `mcp.run()`:
>
> ```python
> if hasattr(mcp, "app") and mcp.app is not None:
>     mcp.app.add_middleware(RequestContextMiddleware)
> ```
>
> Apply `_get_end_user_email()` consistently across all three persistence tools. The
> reference repo is inconsistent here — one of its tools takes `email` as a parameter
> with a hardcoded default, which is a data-leak bug. Do not replicate it.
>
> ### schema_saved_locations.sql
>
> Reference only; I run it manually.
>
> ```sql
> CREATE TABLE IF NOT EXISTS saved_locations (
>     email    TEXT NOT NULL,
>     location TEXT NOT NULL,
>     added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
>     PRIMARY KEY (email, location)
> );
> ```
>
> ### README.md
>
> Cover: which weather API and why; the tool list with signatures; the adapter/server
> split and why it exists; setup and deploy steps; the agent system prompt; and the
> thresholds used in `assess_outdoor_conditions` with a note that they are chosen
> defaults rather than derived.
>
> Include a section for three worked examples — I will paste in the agent's actual
> responses after testing.
>
> ### Constraints
>
> - No secrets or API keys anywhere (Open-Meteo needs none)
> - Clean error dicts, never stack traces, at every boundary
> - Type hints on all functions
> - Readable over clever — this is a learning exercise

---

## After Claude Code finishes

### 1. Test the adapter as plain functions first

In a Databricks notebook, before deploying anything:

```python
from weather_client import get_current, get_daily_forecast, resolve_location

print(resolve_location("Chicago"))
print(get_current("Chicago"))
print(get_daily_forecast("Austin", 3))
print(resolve_location("Xyzzyville"))   # should return {"error": ...}
```

If these return clean dicts, the MCP layer is a thin wrapper over working code.
If they do not, fix them here — debugging through an MCP transport is much harder.

### 2. Deploy

Compute → Apps → Create app → Custom. **Name it starting with `mcp-`** (e.g.
`mcp-weather`) so it is recognised as an MCP server. Point the source at the
`mcp_server/` subfolder so it picks up that folder's `app.yaml`.

Copy the app URL. The MCP endpoint is `https://<app-url>/mcp`.

### 3. Register as an external MCP

AI Gateway → MCPs → Add MCP. Paste the app URL as a streamable-HTTP endpoint,
name it `weather-tools`, save. Databricks introspects the server and should list
your three tools. **If it lists zero tools, the transport is wrong** — check that
FastMCP is serving streamable HTTP and not stdio.

### 4. Build the agent

Agent Bricks → Create agent → Custom LLM. Add the `weather-tools` MCP server.

System prompt:

> You are a weather assistant. Answer only from data returned by your tools — never
> state a temperature, forecast, or condition you did not retrieve from a tool call.
>
> Use `get_current_weather` for questions about right now. Use `get_forecast` when the
> user asks what the weather will be. Use `assess_outdoor_conditions` when the user asks
> for a judgement or recommendation — whether to bring an umbrella or a jacket, whether
> a day is good for an outdoor activity — and explain the factors it returns rather than
> just repeating the verdict.
>
> If a tool returns an error, tell the user plainly what failed and ask them to clarify
> the location. Do not guess, and do not substitute general knowledge for a failed call.

### 5. Capture the evidence

Four natural-language questions, each exercising a different tool. Suggested:

| Question | Should call |
|---|---|
| "What's the weather in Chicago right now?" | `get_current_weather` |
| "What's the forecast for Austin over the next 3 days?" | `get_forecast` |
| "Should I bring an umbrella to Seattle tomorrow?" | `assess_outdoor_conditions` |
| "Save Vancouver to my locations, then check them all" | `add_saved_location` → `check_saved_locations` |

That last one is the strongest demo: a **write** followed by a composite read, in one
turn, with the agent chaining two tools on its own.

Screenshot each showing **the tool call and its arguments**, not just the final
answer. The tool-calling trace is what is being graded.

Add a fifth with a nonsense location to demonstrate clean error handling.

---

## Known risks

| Risk | Symptom | Mitigation |
|---|---|---|
| Agent Bricks unavailable on Free Edition | No Agent Bricks in sidebar | Use AI Playground; note the substitution in the README |
| Wrong MCP transport | Registration lists zero tools | Must be `mcp.run(transport="http", ...)` — the default is stdio, which has no URL |
| App name lacks `mcp-` prefix | Not recognised as an MCP server | Rename — the name cannot be changed after creation, so get it right the first time |
| App slot limit | Cannot create the app | Delete an already-submitted app |
| `open-meteo.com` blocked | Timeout on every call | Verify LinkedIn identity to unlock outbound internet |
| App auto-stops after 24h | Submitted URL is dead | Redeploy immediately before submitting; screenshots are the durable artifact |
| **Double base64** | psycopg2 fails on gibberish that is not a URL | Store the URL plain; decode once in code |
| **Secret ACL missing** | `secret-scopes.secrets/get permission denied` | `databricks secrets put-acl database users READ` |
| **Missing table grant** | Reads work, writes fail | `GRANT ... ON saved_locations TO "student-3"` |
| Missing `import os` | `NameError: name 'os' is not defined` | Previously hit — check imports before deploying |

---

## Stretch goals, ranked by effort

1. **Multi-city comparison** — `compare_cities(locations, day_offset)`. One extra tool
   over the existing adapter. Cheap, and a listed stretch in the assignment.
2. **Severe weather alerts** — layer in NWS `/alerts/active?area={state}` as a second
   source. You have this client code from Day 2. US-only, but fine as an add-on.
3. **Historical lookup** — Open-Meteo has an archive endpoint; another adapter function.
4. **Query logging + dashboard** — log each tool call to a `weather_queries` table, then
   a second Flask app reads it. This is the assignment's listed optional dashboard.
   Costs a second app slot, and `lakebase.py` already exists so the write is trivial.

---

## Submission

- [ ] Repo pushed, link ready
- [ ] MCP server app URL (redeploy immediately before submitting — apps stop after 24h)
- [ ] README: API choice and why, tool list with signatures, adapter/server split
      rationale, setup steps, thresholds used in `assess_outdoor_conditions`, and a
      note that no secrets were needed because Open-Meteo is keyless
- [ ] Agent system prompt included in the repo or README
- [ ] Screenshots: 3 questions showing tool calls *with arguments*, plus final answers
- [ ] Screenshot: a bad-location query returning a clean error
- [ ] Screenshot: AI Gateway listing the three registered tools
- [ ] If Agent Bricks was unavailable, the README says so and explains the
      AI Playground substitution

The tool-calling traces matter more than the answers. A screenshot showing only
"It will rain in Seattle tomorrow" proves nothing; one showing
`assess_outdoor_conditions(location="Seattle", day_offset=1)` and the returned
factors proves the whole assignment.
