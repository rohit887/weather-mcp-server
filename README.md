# Weather MCP Server + Agent (Day 3)

A [FastMCP](https://github.com/jlowin/fastmcp) server exposing weather tools,
deployed as a **Databricks App**, wired to a **Databricks Agent Bricks** agent
that answers natural-language weather questions and makes simple recommendations.
Follows the Day 3 `databricks-lakebase-app-day-3` reference pattern: an MCP
server plus a thin adapter module, with an optional dashboard app alongside.

## Weather API and auth

**Open-Meteo** (`open-meteo.com`) — chosen because it needs **no API key and no
signup**, so the whole pipeline can be built and tested before any secrets
management. Global coverage, one call for current + daily forecast, no grid-hop.

Because Open-Meteo is keyless, **no weather API secret is stored** — the
"store the key as a Databricks secret" requirement does not apply to it. The
only secret in play is the Lakebase Postgres connection URL used by the
persistence tools and the dashboard.

## Architecture

```
Agent Bricks agent ──> AI Gateway (MCP) ──> mcp-weather App ──> Open-Meteo API
                                                   │
                                                   └──> Lakebase (Postgres)
                                                              ▲
                        weather-dashboard App ───────────────┘  (reads audit log)
```

Two Databricks Apps:

| App | Folder | Role |
|---|---|---|
| `mcp-weather` | `mcp_server/` | FastMCP server, streamable-HTTP, serves `/mcp` |
| `weather-dashboard` | `dashboard/` | Flask app showing recent agent tool calls |

**The adapter/server split.** MCP tool functions are thin wrappers only. All
HTTP + parsing lives in `weather_client.py`; all SQL lives in `lakebase.py`.
No `@mcp.tool` function calls `requests` or runs raw SQL directly. This is a
graded requirement, and it also lets each module be tested as plain functions
before any MCP transport exists.

## Files

```
mcp_server/
├── app.yaml                    # Databricks App config (secret scope/key NAMES only)
├── requirements.txt
├── weather_mcp_server.py       # @mcp.tool wrappers + request-context middleware
├── weather_client.py           # Open-Meteo adapter (all HTTP + parsing)
├── lakebase.py                 # Postgres helper: run_query / run_write / log_query
├── schema_saved_locations.sql  # DDL + grants (run manually)
└── schema_weather_queries.sql  # DDL + grants for the dashboard audit log
dashboard/
├── app.yaml
├── requirements.txt
├── app.py                      # Flask read-only dashboard
├── lakebase.py                 # read helper (self-contained)
└── templates/index.html
README.md
```

## Tools

Required three plus persistence, a composite, and a health check:

| Tool | Signature | Purpose |
|---|---|---|
| `get_current_weather` | `(location: str)` | Current temp, humidity, wind, conditions |
| `get_forecast` | `(location: str, days: int = 3)` | Daily highs/lows, precip %, wind (1–7 days) |
| `assess_outdoor_conditions` | `(location: str, day_offset: int = 0)` | **Derived judgment** — verdict + factors |
| `add_saved_location` | `(location: str)` | Save a location for the current user |
| `get_saved_locations` | `()` | List the user's saved locations |
| `check_saved_locations` | `()` | Assess every saved location, worst-first |
| `health_check` | `()` | Row count of `saved_locations` (secret + DB smoke test) |

Every tool returns a **status dict** (`{"status": "ok" | "error" | "not_found", ...}`)
and never raises — the agent receives a readable error, not a stack trace.

### The prediction tool applies real logic

`assess_outdoor_conditions` does **not** echo the API. It applies fixed
thresholds and returns a verdict plus the factors that drove it. The worst
triggered factor determines the verdict; all triggered factors are returned so
the agent can explain the call.

**Thresholds — chosen defaults, not derived from data:**

| Condition | Verdict contribution |
|---|---|
| precipitation probability > 60% | `poor` (umbrella needed) |
| precipitation probability 30–60% | `marginal` (umbrella advisable) |
| max wind speed > 40 km/h | `poor` |
| max temperature > 35 °C or min < −5 °C | `poor` |
| UV index > 8 | `marginal` (sun protection) |
| none of the above | `good` |

## User identity

The persistence tools identify the user from the `x-forwarded-user` /
`x-forwarded-email` headers Databricks injects (captured by a Starlette
middleware into a `ContextVar`), **never from a tool argument** — otherwise a
model could fabricate an email and read another user's data. Locally it falls
back to the service principal.

## Setup

### 1. Lakebase (run once, in the Day 3 project)

1. Create a **password-auth** role `student-3`; copy the password (shown once).
2. Store the connection URL **plain** (Databricks base64-encodes at rest; the
   code decodes once — do not pre-encode):
   ```bash
   databricks secrets put-secret database lakebase-url-day3 \
     --string-value 'postgresql://student-3:<PASSWORD>@<HOST>:5432/databricks_postgres?sslmode=require'
   ```
3. Run `mcp_server/schema_saved_locations.sql` and `mcp_server/schema_weather_queries.sql`
   in the SQL editor (they include the grants).
4. Ensure the scope ACL grants the `users` group READ:
   ```bash
   databricks secrets put-acl database users READ
   ```

### 2. Test the adapter as plain functions first

Before deploying, in a notebook:
```python
from weather_client import resolve_location, get_current, get_daily_forecast
print(resolve_location("Chicago"))
print(get_current("Chicago"))
print(get_daily_forecast("Austin", 3))
print(resolve_location("Xyzzyville"))   # -> {"error": ...}
```
Clean dicts here mean the MCP layer is a thin wrapper over working code.

### 3. Deploy the apps

Compute → Apps → Create app → Custom.
- Name the MCP app **starting with `mcp-`** (e.g. `mcp-weather`) so it is
  recognised as an MCP server; point its source at `mcp_server/`.
- Deploy the dashboard from `dashboard/` (any name, e.g. `weather-dashboard`).

The MCP endpoint is `https://<mcp-app-url>/mcp`. Hit `health_check` first to
confirm the secret + DB path before touching the agent.

### 4. Register the MCP server

AI Gateway → MCPs → Add MCP. Paste the app URL as a streamable-HTTP endpoint,
name it `weather-tools`, save. Databricks should introspect and list the tools.
If it lists **zero**, the transport is wrong — the server must run
`mcp.run(transport="http", ...)`, not stdio.

### 5. Build the agent

Agent Bricks → Create agent → Custom LLM → add the `weather-tools` MCP server.
(If Agent Bricks is unavailable on Free Edition, use the **AI Playground** with
the registered MCP server instead — same tool-calling traces.)

**System prompt:**

> You are a weather assistant. Answer only from data returned by your tools —
> never state a temperature, forecast, or condition you did not retrieve from a
> tool call.
>
> Use `get_current_weather` for questions about right now. Use `get_forecast`
> when the user asks what the weather will be. Use `assess_outdoor_conditions`
> when the user asks for a judgement or recommendation — whether to bring an
> umbrella or a jacket, whether a day is good for an outdoor activity — and
> explain the factors it returns rather than just repeating the verdict. Use
> `add_saved_location`, `get_saved_locations`, and `check_saved_locations` to
> manage and report on the user's saved places.
>
> If a tool returns an error, tell the user plainly what failed and ask them to
> clarify the location. Do not guess, and do not substitute general knowledge
> for a failed call.

## Demonstration

_Paste the agent's actual responses and tool-call screenshots here after
testing. Capture the tool call **with its arguments**, not just the final
answer — the trace is what's graded._

| # | Question | Expected tool |
|---|---|---|
| 1 | "What's the weather in Chicago right now?" | `get_current_weather` |
| 2 | "What's the forecast for Austin over the next 3 days?" | `get_forecast` |
| 3 | "Should I bring an umbrella to Seattle tomorrow?" | `assess_outdoor_conditions` |
| 4 | "Save Vancouver to my locations, then check them all" | `add_saved_location` → `check_saved_locations` |
| 5 | "What's the weather in Xyzzyville?" (bad location) | clean error, no stack trace |

## Dashboard

`weather-dashboard` reads the `weather_queries` audit table that the MCP server
writes to (best-effort — logging never breaks a weather tool) and lists the
most recent tool calls with their arguments, verdicts, and summaries.
