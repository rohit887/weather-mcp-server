# Weather MCP Server + Agent (Day 3)

A [FastMCP](https://github.com/jlowin/fastmcp) server exposing weather tools,
deployed as a **Databricks App**, wired to a **Databricks agent** (created from
the AI Playground and deployed with a chat interface) that answers
natural-language weather questions and makes simple recommendations. Follows the
Day 3 `databricks-lakebase-app-day-3` reference pattern: an MCP server plus a
thin adapter module.

## Links

| Resource | URL |
|---|---|
| GitHub repo | https://github.com/rohit887/weather-mcp-server |
| Agent (chat interface) | https://agent-weather-7474660501957387.aws.databricksapps.com/ |
| MCP server app | https://mcp-weather-server-7474660501957387.aws.databricksapps.com/ |
| MCP endpoint | https://mcp-weather-server-7474660501957387.aws.databricksapps.com/mcp |

> Databricks Apps auto-stop after inactivity; if a URL is unresponsive, redeploy
> the app. The screenshots in `snapshots/` are the durable evidence.

## Weather API and auth

**Open-Meteo** (`open-meteo.com`) — chosen because it needs **no API key and no
signup**, so the whole pipeline can be built and tested before any secrets
management. Global coverage, one call for current + daily forecast, no grid-hop.

Because Open-Meteo is keyless, **no weather API secret is stored** — the
"store the key as a Databricks secret" requirement does not apply to it. The
only secret in play is the Lakebase Postgres connection URL used by the
persistence tools, stored in a Databricks secret (never committed to the repo).

## Architecture

```
Databricks agent (chat) ──> AI Gateway (MCP) ──> mcp-weather-server App ──> Open-Meteo API
                                                          │
                                                          └──> Lakebase (Postgres)
```

One Databricks App hosts the MCP server:

| App | Folder | Role |
|---|---|---|
| `mcp-weather-server` | `mcp_server/` | FastMCP server, streamable-HTTP, serves `/mcp` |

MCP endpoint: `https://mcp-weather-server-7474660501957387.aws.databricksapps.com/mcp`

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
├── schema_weather_queries.sql  # DDL + grants for the optional audit log
└── verify_setup.py             # notebook: pre-flight secret/DB/adapter checks
snapshots/                      # agent tool-call screenshots (see Demonstration)
README.md
```

## Tools

The required three (current, forecast, derived judgment) plus saved-location
persistence, a composite, and a health check:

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
3. Run `mcp_server/schema_saved_locations.sql` (and optionally
   `mcp_server/schema_weather_queries.sql`) in the SQL editor — they include the grants.
4. Ensure the scope ACL grants the `users` group READ:
   ```bash
   databricks secrets put-acl database users READ
   ```

### 2. Test the adapter as plain functions first

Before deploying, run `mcp_server/verify_setup.py` as a notebook, or:
```python
from weather_client import resolve_location, get_current, get_daily_forecast
print(resolve_location("Chicago"))
print(get_current("Chicago"))
print(get_daily_forecast("Austin", 3))
print(resolve_location("Xyzzyville"))   # -> {"error": ...}
```
Clean dicts here mean the MCP layer is a thin wrapper over working code.

### 3. Deploy the app

Compute → Apps → Create app → Custom. Name it **starting with `mcp-`** (e.g.
`mcp-weather-server`) so it is recognised as an MCP server; point its source at
`mcp_server/`. The MCP endpoint is `https://<app-url>/mcp`. Hit `health_check`
first to confirm the secret + DB path before touching the agent.

### 4. Register the MCP server

AI Gateway → MCPs → Add MCP. Paste the app URL as a streamable-HTTP endpoint and
save. Databricks introspects the server. (For Databricks-App-hosted servers the
console shows *"Tools list coming soon"* — the tools are still served; confirm by
calling them from the Playground.) The transport must be
`mcp.run(transport="http", ...)`, not stdio.

### 5. Build the agent

From the registered MCP server, click **Try in Playground**, add the system
prompt below, then use **Create agent** to deploy it with a chat interface.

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

Five natural-language questions run against the agent, each showing the tool
call **with its arguments** and the returned JSON. Model: Llama 4 Maverick.

The agent is deployed as its own Databricks App with a chat interface
(`agent-weather-…databricksapps.com`) — here answering an umbrella question by
calling `assess_outdoor_conditions` and explaining the factors:

![Deployed agent chat interface](snapshots/agent-app-snapshot.png)

### 1. Current conditions → `get_current_weather`
*"What's the weather in Chicago right now?"* → calls `get_current_weather({"location": "Chicago"})`,
returns 26.7 °C, 58 % humidity, 8.7 km/h, overcast.

![Chicago current weather](snapshots/query2.png)

### 2. Forecast → `get_forecast`
*"What's the forecast for Austin over the next 3 days?"* → calls
`get_forecast({"location": "Austin", "days": 3})`, returns a 3-day daily forecast.

![Austin 3-day forecast](snapshots/query1.png)

### 3. Derived judgment → `assess_outdoor_conditions`
*"Should I bring an umbrella to Seattle tomorrow?"* → calls
`assess_outdoor_conditions({"location": "Seattle", "day_offset": 1})`, returns
`verdict: "good"` with factors and metrics; the agent explains the 2 % rain
chance rather than just asserting.

![Seattle umbrella assessment](snapshots/query3.png)

### 4. Write + composite chain → `add_saved_location` → `check_saved_locations`
*"Save Vancouver to my locations, then check them all"* → the agent chains a
write (`add_saved_location({"location": "Vancouver"})` → *Saved 'Vancouver'*)
followed by the composite `check_saved_locations()` on its own.

![Save + check saved locations](snapshots/query4.png)

### 5. Clean error handling → bad location
*"What's the weather in Xyzzyville?"* → the tool returns a clean error status
(no stack trace) and the agent asks the user to clarify the location instead of
guessing.

![Bad location clean error](snapshots/query5.png)

## Notes

- **No secrets in the repo.** Open-Meteo is keyless; the Lakebase URL lives only
  in the Databricks secret scope `database` / key `lakebase-url-day3`.
- **Audit log (optional).** The MCP server writes a best-effort row to a
  `weather_queries` table per tool call (logging never breaks a weather tool). A
  small dashboard app to visualize it was prototyped but not shipped, as it is an
  optional stretch beyond the assignment's requirements.
