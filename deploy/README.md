# Deploying Groww MCP to Azure Container Apps (remote endpoint for Claude)

This folder turns the stdio-based `growmcp` server into a **remote MCP endpoint**
reachable over HTTPS, and deploys it to **Azure Container Apps**. You can then add
it to Claude.ai (Pro) as a custom connector.

## What's here

| File | Purpose |
|---|---|
| `http_server.py` | Runs the FastMCP server over **Streamable HTTP** with a bearer-token guard |
| `routine_scheduler.py` | In-process background worker that fires a Claude Code Routine on a schedule |
| `admin/` | Admin console: SQLite store, API routes, and static UI (Dashboard + Settings) |
| `Dockerfile` | Builds the remote HTTP image (build context = repo root) |
| `deploy.sh` | One-shot deploy: ACR build + Container Apps create/update |
| `.env.example` | Template for credentials + Azure settings (copy to `.env`) |


## Why the wrapper?

The upstream server runs over **stdio** (`mcp.run(transport="stdio")`), which only
works for a local client like Claude Desktop. Claude.ai (web) needs a **remote**
MCP server over HTTPS. FastMCP already supports Streamable HTTP, so `http_server.py`
just serves that transport and adds a shared **bearer token** in front, since the
endpoint controls a real trading account.

---

## Prerequisites

```bash
az login
az extension add --name containerapp --upgrade
az provider register -n Microsoft.App
az provider register -n Microsoft.OperationalInsights
```

## 1. Configure

```bash
cd /Users/haritshah/Documents/Repo/growwmcp
cp deploy/.env.example deploy/.env
# edit deploy/.env:
#   GROWW_TOTP_TOKEN, GROWW_TOTP_SECRET   (from Groww Trade API portal)
#   MCP_BEARER_TOKEN                      (openssl rand -hex 32)
#   ACR_NAME must be globally unique
```

Generate a strong bearer token:
```bash
openssl rand -hex 32
```

## 2. (Optional) Test locally before deploying

```bash
pip install -e . "uvicorn>=0.30"
export GROWW_TOTP_TOKEN=... GROWW_TOTP_SECRET=... MCP_BEARER_TOKEN=testtoken
python deploy/http_server.py
# in another shell:
curl http://localhost:8080/health           # -> ok
curl -i http://localhost:8080/mcp            # -> 401 unauthorized (no token)
```

## 3. Deploy

```bash
./deploy/deploy.sh
```

The script prints your endpoint at the end, e.g.:
```
https://groww-mcp.<hash>.centralindia.azurecontainerapps.io/mcp
```

## 4. Add to Claude (Pro)

1. Claude.ai → **Settings → Connectors → Add custom connector**
2. Name: `Groww`
3. URL: `https://<fqdn>/mcp?token=<MCP_BEARER_TOKEN>`
   - The token is passed as a query param so it works even without a custom-header field.
   - Clients that support headers can instead send `Authorization: Bearer <token>`.
4. Save and connect. The Groww trading tools should appear.

---

## Background worker: Claude Pro routine trigger

The same container also runs an **in-process background worker**
(`routine_scheduler.py`) that fires a Claude Code Routine on a schedule — no
extra container, VM, or cron needed.

- **Schedule:** every 10 minutes, **09:00–15:30 IST inclusive, Mon–Fri**
  (implemented with two APScheduler cron triggers so 15:30 is the exact last fire).
- **What it does:** `POST` to the routine `.../fire` endpoint with the required
  Anthropic headers, equivalent to:
  ```bash
  curl -X POST "$CLAUDE_ROUTINE_URL" \
    -H "Authorization: Bearer $CLAUDE_ROUTINE_TOKEN" \
    -H "anthropic-version: 2023-06-01" \
    -H "anthropic-beta: experimental-cc-routine-2026-04-01" \
    -H "Content-Type: application/json" \
    -d '{"text": "Scheduled trigger from Groww MCP container."}'
  ```
- **Why in-process is safe here:** the app runs a single always-on replica
  (`min-replicas=1`, `max-replicas=1`), so exactly one scheduler runs and there
  are **no duplicate fires**. Failures are caught + logged and never crash the
  MCP server.

### Config (set in `deploy/.env`, injected by `deploy.sh`)

| Variable | Default | Notes |
|---|---|---|
| `CLAUDE_ROUTINE_TOKEN` | *(required)* | The `sk-ant-oat01-...` token. Stored as ACA secret `claude-routine-token`. |
| `ROUTINE_SCHEDULER_ENABLED` | `true` | Set `false` to disable the worker without redeploying code. |
| `CLAUDE_ROUTINE_URL` | `.../trig_01EEvbdi88evHYFApjuGTUaq/fire` | The routine trigger endpoint. |
| `ROUTINE_EXTRA_TEXT` | `Scheduled trigger from Groww MCP container.` | Body `text` value. |
| `ROUTINE_TIMEZONE` | `Asia/Kolkata` | IANA tz used by the cron schedule. |

### Test / verify

```bash
# One-off fire, locally (no scheduler):
export CLAUDE_ROUTINE_TOKEN=sk-ant-oat01-...
ROUTINE_FIRE_NOW=true python deploy/routine_scheduler.py

# Run the scheduler locally:
export ROUTINE_SCHEDULER_ENABLED=true CLAUDE_ROUTINE_TOKEN=sk-ant-oat01-...
python deploy/routine_scheduler.py

# In production, watch fires in the container logs:
az containerapp logs show -n groww-mcp -g groww-mcp-rg --follow | grep -i routine
```

> **Scaling note:** if you ever raise `max-replicas` above 1, each replica would
> run its own scheduler and fire duplicates. In that case switch to a leader lock
> or move this to a dedicated **Azure Container Apps Job** with `--cron-expression`.
> Also note the schedule fires on **all weekdays including NSE market holidays**;
> add a holiday check if you need to skip them.

---

## Admin console

The same container also serves an **admin console** at `/admin` (no auth for now)
that lets you manage the routine scheduler and inspect run history **without
redeploying**.

### Dashboard tab
- **Run history** — paginated table of every routine fire (scheduled + manual),
  with timestamp, trigger type, status, HTTP status, and run ID.
- **Response payload** — click any response cell to view the full payload in a modal.
- **Run Now** — manually fire the routine immediately and see the result.
- **Filters** — filter by trigger type (scheduled/manual) and status (fired/error).

### Settings tab
- **Routines list** — shows every configured routine as a card with its URL,
  cron expression, timezone, token (masked), and extra text.
- **Add Routine** — create a new routine with its own:
  - **Name** — human-readable label.
  - **Routine URL** — the `.../fire` endpoint.
  - **Token** — the `sk-ant-oat01-...` bearer token for that routine.
  - **Cron expression** — 5-field cron, `;`-separated for multiple expressions.
    Validated before saving; takes effect immediately.
  - **Timezone** — IANA tz name (e.g. `Asia/Kolkata`).
  - **Extra text** — the `text` value sent in the routine fire body.
  - **Enabled** — toggle whether the routine is scheduled.
- **Edit / Delete** — update or remove a routine from the card's action buttons
  (editing an existing routine keeps the token unless you type a new one).
- Each routine can be fired manually from its card ("Run Now") or from the
  Dashboard's routine selector.

### Persistence
Routines and run history are stored in a SQLite DB at `/app/data/admin.db`,
backed by an **Azure Files share** mounted into the container. This means your
routine configs and run history **survive restarts and redeploys**.

The same Azure Files share also backs the MCP server's **persistent JSON
storage** tools (`store_data`, `get_data`, `list_data`, `delete_data`). Raw
JSON documents are written to `/app/data/storage/*.json` (override with the
`MCP_STORAGE_DIR` env var), so Claude can persist analysis results, watchlists,
trade notes, etc. across sessions and redeploys.

### Access
```
https://<fqdn>/admin
```

> **Note:** The admin console is currently **unauthenticated** (per requirements).
> Before exposing it publicly, add auth (e.g. an admin bearer token or IP allowlist).

---

## Notes & caveats


- **Always-on:** `min-replicas=1`, `max-replicas=1`. MCP sessions are stateful, so we
  avoid scale-to-zero and multi-replica load balancing. Cost is roughly a few USD/month.
- **Security:** The bearer token is the only thing protecting your trading account —
  keep it secret and rotate it (`az containerapp secret set ... mcp-bearer-token=...`)
  if leaked.
- **TPIN:** Selling DEMAT holdings still requires manual TPIN verification in the Groww
  app; this cannot be automated via the API.
- **TOTP method** is used (no daily approval). If you ever switch to API Key/Secret,
  note those require daily re-approval on Groww.
- **Logs:** `az containerapp logs show -n groww-mcp -g groww-mcp-rg --follow`

## Tear down

```bash
az group delete -n groww-mcp-rg --yes --no-wait
```
