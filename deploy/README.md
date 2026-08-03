# Deploying Groww MCP to Azure Container Apps (remote endpoint for Claude)

This folder turns the stdio-based `growmcp` server into a **remote MCP endpoint**
reachable over HTTPS, and deploys it to **Azure Container Apps**. You can then add
it to Claude.ai (Pro) as a custom connector.

## What's here

| File | Purpose |
|---|---|
| `http_server.py` | Runs the FastMCP server over **Streamable HTTP** with a bearer-token guard |
| `routine_scheduler.py` | In-process background worker that fires a Claude Code Routine on a schedule |
| `admin/` | Admin console: SQLite store, API routes, and static UI (Dashboard + Settings + Data) |
| `Dockerfile` | Builds the remote HTTP image (build context = repo root) |
| `deploy.sh` | Deploys the **Navodit** environment: ACR build + Container Apps create/update |
| `deploy-harit.sh` | Deploys the **Harit** environment (separate resources, same image) |
| `deploy-all.sh` | Deploys **both** environments: build once, then Navodit + Harit |
| `.env.example` | Template for Navodit's credentials + Azure settings (copy to `.env`) |
| `.env.harit.example` | Template for Harit's credentials + Azure settings (copy to `.env.harit`) |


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

Deploy the **Navodit** environment (unchanged behavior; this is the environment
already live today with its existing egress IP, URL, and tokens):

```bash
./deploy/deploy.sh
```

The script prints your endpoint at the end, e.g.:
```
https://groww-mcp.<hash>.centralindia.azurecontainerapps.io/mcp
```

## 4. Multi-environment: Navodit + Harit

The repo supports **two independent environments** — **Navodit** and **Harit**.
Both run the **exact same image** (`growwmcp:latest` from the shared ACR), but
each has its own:

- **Groww account** — different `GROWW_TOTP_TOKEN` / `GROWW_TOTP_SECRET`
- **Claude account** — different `CLAUDE_ROUTINE_TOKEN` / `CLAUDE_ROUTINE_URL`
- **MCP bearer token** — different `MCP_BEARER_TOKEN`
- **Static egress IP** — each environment has its own Public IP + NAT Gateway;
  whitelist **both** IPs with Groww
- **Storage** — separate Azure Storage account + Files share per environment
- **Endpoint / URL** — separate Container App + FQDN per environment

Navodit's existing deployment is **not modified** by adding Harit — same egress
IP, same URL, same tokens, same everything.

### Config files

| Environment | Config file | Template |
|---|---|---|
| Navodit | `deploy/.env` | `deploy/.env.example` |
| Harit | `deploy/.env.harit` | `deploy/.env.harit.example` |

```bash
cp deploy/.env.example     deploy/.env         # Navodit (existing, already filled)
cp deploy/.env.harit.example deploy/.env.harit # Harit (fill in Harit's values)
```

Fill in Harit's real values in `deploy/.env.harit`:
- `GROWW_TOTP_TOKEN`, `GROWW_TOTP_SECRET` — **Harit's** Groww Trade API credentials
- `MCP_BEARER_TOKEN` — generate with `openssl rand -hex 32`
- `CLAUDE_ROUTINE_TOKEN` — **Harit's** `sk-ant-oat01-...` token

Both files are gitignored — never commit them.

### Deploy commands

```bash
# Deploy ONLY Navodit (exactly as before)
./deploy/deploy.sh

# Deploy ONLY Harit (builds image + deploys Harit)
./deploy/deploy-harit.sh

# Deploy ONLY Harit (skip rebuild — reuse image already in ACR)
./deploy/deploy-harit.sh --skip-build

# Deploy BOTH (deploy.sh builds the image once, then Harit reuses it)
./deploy/deploy-all.sh
```

After deploying Harit the script prints Harit's **new static egress IP** and
MCP endpoint — add that IP to the Groww whitelist for Harit's Groww account.
Navodit's IP and endpoint are unchanged.

## 5. Add to Claude (Pro)

1. Claude.ai → **Settings → Connectors → Add custom connector**
2. Name: `Groww`
3. URL: `https://<fqdn>/mcp?token=<MCP_BEARER_TOKEN>`
   - The token is passed as a query param so it works even without a custom-header field.
   - Clients that support headers can instead send `Authorization: Bearer <token>`.
4. Save and connect. The Groww trading tools should appear.

---

## 6. Background worker: Claude Pro routine trigger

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

## 7. Admin console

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

Routine configs, run history and everything written by the MCP data-storage
tools **survive restarts and redeploys**, backed by the Azure Files share
`groww-admin-data` mounted at `/app/data`.

Two separate SQLite databases are used — `admin.db` (routines + run history) and
`mcpdata.db` (LLM documents, override with `MCP_DATA_DB_PATH`). Keeping them
apart means LLM writes never contend for the same write lock as the scheduler,
and operational config can be reset without touching user data. See
[Data storage tools](#data-storage-tools).

#### How it works: snapshots, not a live DB on the share

**SQLite cannot run directly on Azure Files SMB.** SMB doesn't honour the
byte-range locks SQLite needs, so the first write fails with
`sqlite3.OperationalError: database is locked` and the container crash-loops.
Confirmed in production — mounting the share left a **0-byte `admin.db`**
behind, the exact signature of SQLite creating the file then failing to write.

Plain file I/O on the same share works fine. So `src/growmcp/dbsync.py` runs
SQLite on the container's **local disk** (`/tmp/growmcp-db`) and copies the `.db`
files to the share:

| When | What happens |
|---|---|
| **Startup** | Copy share → local, so the app resumes from the last snapshot |
| **Every `DB_SNAPSHOT_INTERVAL_SECONDS`** | If the DB changed, copy local → share |
| **Shutdown** | One final copy, so a graceful stop loses nothing |

Snapshots use SQLite's online backup API into a local temp file (consistent even
mid-write), then a plain byte copy plus atomic rename onto the share. Change
detection uses `Connection.total_changes`, so no write path needs to call into
the sync layer.

**Trade-off:** an *ungraceful* kill can lose up to
`DB_SNAPSHOT_INTERVAL_SECONDS` (default 10s) of writes. A graceful stop, restart
or redeploy loses nothing. For routine config and LLM notes that's a fair trade
for keeping ordinary SQLite semantics — indexes and `json_extract` queries all
still work. If you need zero-loss durability, move to Azure Files **NFS**
(Premium FileStorage, real POSIX locking, run `STORAGE_TYPE=NfsAzureFile`) or a
managed Postgres.

| Variable | Default | Notes |
|---|---|---|
| `DB_SNAPSHOT_ENABLED` | `true` in Azure | When false, SQLite writes straight to its path (local/stdio behaviour). |
| `DB_SNAPSHOT_INTERVAL_SECONDS` | `10` | Snapshot cadence, and the worst-case loss window. |
| `DB_SNAPSHOT_LOCAL_DIR` | `/tmp/growmcp-db` | Where SQLite actually runs. |

> **History:** this README previously claimed data survived restarts while it
> silently did not. The old `deploy.sh` attached the volume with an ARM REST
> `PATCH`, which **discards `template.volumes`** — the mount was a no-op, so
> `admin.db` was ephemeral and the SQLite/SMB problem stayed hidden. `deploy.sh`
> now uses `az containerapp update --yaml` and **verifies** the volume attached,
> failing loudly if not.

### Data tab
The **Data** tab browses everything the MCP `store_data` tool has saved:
collections in the sidebar, documents in a filterable/paged table (by key
prefix or tag), "View" to inspect the raw JSON, and delete for a single
document or a whole collection.

### Access
```
https://<fqdn>/admin
```

> **Note:** The admin console is currently **unauthenticated** (per requirements).
> Before exposing it publicly, add auth (e.g. an admin bearer token or IP allowlist).

---

## 8. Data storage tools

The MCP server exposes a generic **JSON document store** so Claude can keep
state across sessions (trade journals, watchlists, strategy notes, analysis
output). Data is stored **raw** — no schema is imposed.

| Tool | Purpose |
|---|---|
| `store_data` | Create/replace a document. Auto-generates a key if omitted. Supports `tags` and `ttl_seconds`. |
| `get_data` | Fetch one document by `collection` + `key`. |
| `list_data` | List a collection (metadata only by default), filter by `key_prefix` / `tag`, paged. |
| `query_data` | Find documents by a field inside the JSON, e.g. `json_path="$.symbol"` with `equals`/`contains`. |
| `update_data` | Update an existing document; `merge=True` shallow-merges top-level fields. Never creates. |
| `delete_data` | Delete one document. |
| `delete_collection` | Wipe a whole collection (requires `confirm=True`). |
| `list_collections` | Discover what's stored — call this at the start of a session. |

**Model:** documents are keyed by `(collection, key)`. A *collection* is just a
namespace (`trade_journal`, `watchlist`, ...). Documents are versioned
(`version` increments on each write) and carry `created_at` / `updated_at`.

### Config

| Variable | Default | Notes |
|---|---|---|
| `MCP_DATA_DB_PATH` | `/app/data/mcpdata.db` | **Durable** location of the SQLite file. In Azure, SQLite actually runs in `/tmp/growmcp-db` and is snapshotted here (see [Persistence](#persistence)). Falls back to `~/.growmcp/mcpdata.db` for local stdio runs. |
| `MCP_DATA_MAX_DOC_BYTES` | `262144` | Max serialized size of a single document. |
| `MCP_DATA_MAX_DOCS` | `10000` | Max documents per collection. |

### Design notes
- **Separate SQLite file from `admin.db`.** SQLite locks are per-file, so LLM
  writes and scheduler writes never contend. It also means the scheduler's
  destructive migration path can never touch user data.
- **Runs on local disk, snapshotted to the share.** SQLite can't run on Azure
  Files SMB at all, so `dbsync.py` keeps the live DB on local disk and copies it
  to the share. See [Persistence](#persistence).
- **No WAL.** SMB doesn't support the shared-memory mmap WAL needs, and the
  snapshot would have to copy the side files too, so the store uses a `TRUNCATE`
  rollback journal plus a process-wide lock and `busy_timeout`.
- **Injection-safe queries.** `query_data`'s `json_path` is validated against a
  strict pattern and comparison values are always bound as SQL parameters.
- **Guard rails.** Size/count limits and a `limit` cap of 500 keep a single tool
  call from blowing up the model's context window.

Browse and manage everything through the admin console's **Data** tab.

---

## 9. Notes & caveats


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

## 10. Tear down

```bash
# Navodit
az group delete -n groww-mcp-rg --yes --no-wait

# Harit
az group delete -n groww-mcp-harit-rg --yes --no-wait
```

> The shared ACR (`growwmcpacr`) lives in Navodit's resource group. Deleting
> Navodit's resource group also deletes the ACR — deploy Harit with a fresh ACR
> name in `deploy/.env.harit` if you need to keep Harit running.
