# Deploying Groww MCP to Azure Container Apps (remote endpoint for Claude)

This folder turns the stdio-based `growmcp` server into a **remote MCP endpoint**
reachable over HTTPS, and deploys it to **Azure Container Apps**. You can then add
it to Claude.ai (Pro) as a custom connector.

## What's here

| File | Purpose |
|---|---|
| `http_server.py` | Runs the FastMCP server over **Streamable HTTP** with a bearer-token guard |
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
