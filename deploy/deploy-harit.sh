#!/usr/bin/env bash
#
# Deploy the Groww MCP server to Azure Container Apps for the HARIT environment.
#
# This is a complete duplicate of the Navodit environment (deploy/deploy.sh),
# but with entirely separate Azure resources so Harit has its own:
#   - static egress IP (needs its own whitelist entry with Groww)
#   - MCP endpoint / URL
#   - Azure Files storage (admin console + stored data)
#   - secrets (Groww TOTP, MCP bearer token, Claude routine token)
#
# Both environments pull the SAME image (`growwmcp:latest`) from the SAME ACR,
# so the code is always identical. Only configuration differs.
#
# Navodit's deployment (deploy.sh) is UNCHANGED — same IP, URL, token, storage.
#
# Prerequisites: same as deploy.sh (az login, containerapp extension, providers).
#
# Usage:
#   ./deploy/deploy-harit.sh                # build image + deploy Harit env
#   ./deploy/deploy-harit.sh --skip-build   # deploy only (image already in ACR)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# ---- Parse args ----
SKIP_BUILD=false
if [[ "${1:-}" == "--skip-build" ]]; then
  SKIP_BUILD=true
fi

# ---- Load shared Azure settings from Navodit's .env (optional) ----
# Only shared settings (AZURE_SUBSCRIPTION, AZURE_LOCATION, ACR_NAME) survive;
# every Navodit resource identifier and credential is explicitly cleared below
# so nothing can leak into the Harit environment.
if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
  set +a

  # Remember where Navodit's resources live (the shared ACR is there)
  NAVODIT_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-groww-mcp-rg}"

  # ---- Wipe Navodit credentials + per-env resource identifiers ----
  unset GROWW_TOTP_TOKEN GROWW_TOTP_SECRET MCP_BEARER_TOKEN CLAUDE_ROUTINE_TOKEN
  unset AZURE_RESOURCE_GROUP CONTAINERAPPS_ENV CONTAINERAPP_NAME IMAGE_TAG
  unset STORAGE_ACCOUNT STORAGE_SHARE VNET_NAME SUBNET_NAME
  unset PUBLIC_IP_NAME NAT_GATEWAY_NAME
else
  NAVODIT_RESOURCE_GROUP="groww-mcp-rg"
fi

# ---- Required Harit config ----
HARIT_ENV_FILE="${SCRIPT_DIR}/.env.harit"
if [[ ! -f "${HARIT_ENV_FILE}" ]]; then
  echo "ERROR: ${HARIT_ENV_FILE} not found." >&2
  echo "  Copy deploy/.env.harit.example to deploy/.env.harit, fill it in, and re-run." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1091
source "${HARIT_ENV_FILE}"
set +a

: "${GROWW_TOTP_TOKEN:?set GROWW_TOTP_TOKEN in deploy/.env.harit}"
: "${GROWW_TOTP_SECRET:?set GROWW_TOTP_SECRET in deploy/.env.harit}"
: "${MCP_BEARER_TOKEN:?set MCP_BEARER_TOKEN in deploy/.env.harit}"
: "${CLAUDE_ROUTINE_TOKEN:?set CLAUDE_ROUTINE_TOKEN in deploy/.env.harit}"

# ---- Claude routine background worker (in-process scheduler) ----
# Fires the Claude routine every 10 min, 09:00-15:30 IST, weekdays.
ROUTINE_SCHEDULER_ENABLED="${ROUTINE_SCHEDULER_ENABLED:-true}"
CLAUDE_ROUTINE_URL="${CLAUDE_ROUTINE_URL:-https://api.anthropic.com/v1/claude_code/routines/trig_01EEvbdi88evHYFApjuGTUaq/fire}"
ROUTINE_EXTRA_TEXT="${ROUTINE_EXTRA_TEXT:-Scheduled trigger from Groww MCP (Harit) container.}"
ROUTINE_TIMEZONE="${ROUTINE_TIMEZONE:-Asia/Kolkata}"


# ---- Harit Azure resources (all isolated from Navodit) ----
AZURE_LOCATION="${AZURE_LOCATION:-centralindia}"
AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-groww-mcp-harit-rg}"
ACR_NAME="${ACR_NAME:-growwmcpacr}"                      # SHARED with Navodit
CONTAINERAPPS_ENV="${CONTAINERAPPS_ENV:-groww-mcp-harit-env}"
CONTAINERAPP_NAME="${CONTAINERAPP_NAME:-groww-mcp-harit}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
IMAGE="${ACR_NAME}.azurecr.io/growwmcp:${IMAGE_TAG}"

# ---- Azure Files share (durable storage for both SQLite DBs, isolated) ----
STORAGE_ACCOUNT="${STORAGE_ACCOUNT:-growwmcpsaharit}"
STORAGE_SHARE="${STORAGE_SHARE:-groww-harit-data}"
STORAGE_MOUNT_PATH="${STORAGE_MOUNT_PATH:-/app/data}"

# How often the local SQLite files are copied back to the share.
DB_SNAPSHOT_INTERVAL_SECONDS="${DB_SNAPSHOT_INTERVAL_SECONDS:-10}"

# ---- Static egress (separate Public IP + NAT Gateway for Harit) ----
# Gives Harit a GUARANTEED fixed outbound IP to whitelist with Groww.
VNET_NAME="${VNET_NAME:-groww-mcp-harit-vnet}"
SUBNET_NAME="${SUBNET_NAME:-aca-infra-harit}"
VNET_CIDR="${VNET_CIDR:-10.21.0.0/16}"          # separate range from Navodit
SUBNET_CIDR="${SUBNET_CIDR:-10.21.0.0/23}"
PUBLIC_IP_NAME="${PUBLIC_IP_NAME:-groww-egress-pip-harit}"
NAT_GATEWAY_NAME="${NAT_GATEWAY_NAME:-groww-egress-nat-harit}"

if [[ -n "${AZURE_SUBSCRIPTION:-}" ]]; then
  az account set --subscription "${AZURE_SUBSCRIPTION}"
fi

echo "==> [HARIT] Subscription: $(az account show --query name -o tsv)"
echo "==> [HARIT] Region:       ${AZURE_LOCATION}"
echo "==> [HARIT] Resource grp: ${AZURE_RESOURCE_GROUP}"
echo "==> [HARIT] ACR:          ${ACR_NAME}  (shared with Navodit)"
echo "==> [HARIT] Container App: ${CONTAINERAPP_NAME}"

# ---- Resource group ----
az group create -n "${AZURE_RESOURCE_GROUP}" -l "${AZURE_LOCATION}" -o none

# ---- Shared Azure Container Registry ----
# Harit reuses the ACR created by Navodit's deploy (same image for both envs).
# The ACR lives in Navodit's resource group; find it there if not in Harit's.
if ! az acr show -n "${ACR_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  if az acr show -n "${ACR_NAME}" -g "${NAVODIT_RESOURCE_GROUP}" -o none 2>/dev/null; then
    echo "==> Reusing shared ACR '${ACR_NAME}' from '${NAVODIT_RESOURCE_GROUP}'"
  else
    echo "ERROR: ACR '${ACR_NAME}' not found in '${AZURE_RESOURCE_GROUP}' or '${NAVODIT_RESOURCE_GROUP}'." >&2
    echo "  Deploy Navodit first (./deploy/deploy.sh) to create the shared ACR," >&2
    echo "  or set ACR_NAME in deploy/.env.harit." >&2
    exit 1
  fi
fi

# ---- Build image in ACR (skipped with --skip-build) ----
if [[ "${SKIP_BUILD}" == "true" ]]; then
  echo "==> Skipping ACR build (--skip-build) — using ${IMAGE} from ACR."
else
  echo "==> Building image in ACR: ${IMAGE}"
  az acr build \
    --registry "${ACR_NAME}" \
    --image "growwmcp:${IMAGE_TAG}" \
    --file "${REPO_ROOT}/deploy/Dockerfile" \
    "${REPO_ROOT}"
fi

# ---- Azure Storage account + Files share (isolated from Navodit) ----
echo "==> Ensuring Harit Azure Files share for admin data"
az storage account show -n "${STORAGE_ACCOUNT}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null || \
  az storage account create \
    -n "${STORAGE_ACCOUNT}" -g "${AZURE_RESOURCE_GROUP}" -l "${AZURE_LOCATION}" \
    --sku Standard_LRS --kind StorageV2 --allow-blob-public-access false -o none

STORAGE_KEY="$(az storage account keys list -n "${STORAGE_ACCOUNT}" -g "${AZURE_RESOURCE_GROUP}" --query '[0].value' -o tsv)"

az storage share create \
  --account-name "${STORAGE_ACCOUNT}" --account-key "${STORAGE_KEY}" \
  --name "${STORAGE_SHARE}" -o none 2>/dev/null || true

# ---- Static egress: Public IP + NAT Gateway + VNet/subnet (idempotent) ----
echo "==> Ensuring Harit static egress networking (NAT Gateway)"
az provider register -n Microsoft.Network --wait -o none

az network public-ip show -g "${AZURE_RESOURCE_GROUP}" -n "${PUBLIC_IP_NAME}" -o none 2>/dev/null || \
  az network public-ip create \
    -g "${AZURE_RESOURCE_GROUP}" -n "${PUBLIC_IP_NAME}" -l "${AZURE_LOCATION}" \
    --sku Standard --allocation-method Static -o none

az network nat gateway show -g "${AZURE_RESOURCE_GROUP}" -n "${NAT_GATEWAY_NAME}" -o none 2>/dev/null || \
  az network nat gateway create \
    -g "${AZURE_RESOURCE_GROUP}" -n "${NAT_GATEWAY_NAME}" -l "${AZURE_LOCATION}" \
    --public-ip-addresses "${PUBLIC_IP_NAME}" --idle-timeout 10 -o none

az network vnet show -g "${AZURE_RESOURCE_GROUP}" -n "${VNET_NAME}" -o none 2>/dev/null || \
  az network vnet create \
    -g "${AZURE_RESOURCE_GROUP}" -n "${VNET_NAME}" -l "${AZURE_LOCATION}" \
    --address-prefixes "${VNET_CIDR}" -o none

az network vnet subnet create \
  -g "${AZURE_RESOURCE_GROUP}" --vnet-name "${VNET_NAME}" -n "${SUBNET_NAME}" \
  --address-prefixes "${SUBNET_CIDR}" \
  --delegations Microsoft.App/environments \
  --nat-gateway "${NAT_GATEWAY_NAME}" -o none 2>/dev/null || \
  az network vnet subnet update \
    -g "${AZURE_RESOURCE_GROUP}" --vnet-name "${VNET_NAME}" -n "${SUBNET_NAME}" \
    --nat-gateway "${NAT_GATEWAY_NAME}" -o none

SUBNET_ID="$(az network vnet subnet show -g "${AZURE_RESOURCE_GROUP}" --vnet-name "${VNET_NAME}" -n "${SUBNET_NAME}" --query id -o tsv)"
EGRESS_IP="$(az network public-ip show -g "${AZURE_RESOURCE_GROUP}" -n "${PUBLIC_IP_NAME}" --query ipAddress -o tsv)"
echo "==> [HARIT] Static egress IP: ${EGRESS_IP}"

# ---- Container Apps environment (VNet-integrated for static egress) ----
if ! az containerapp env show -n "${CONTAINERAPPS_ENV}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  az containerapp env create \
    -n "${CONTAINERAPPS_ENV}" \
    -g "${AZURE_RESOURCE_GROUP}" \
    -l "${AZURE_LOCATION}" \
    --infrastructure-subnet-resource-id "${SUBNET_ID}" -o none
fi

# ---- ACR credentials for the container app to pull ----
# The shared ACR may live in Harit's resource group or Navodit's (created by
# deploy.sh). Determine which one actually hosts it.
if az acr show -n "${ACR_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  ACR_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP}"
else
  ACR_RESOURCE_GROUP="${NAVODIT_RESOURCE_GROUP}"
fi
ACR_SERVER="$(az acr show -n "${ACR_NAME}" -g "${ACR_RESOURCE_GROUP}" --query loginServer -o tsv)"
ACR_USER="$(az acr credential show -n "${ACR_NAME}" --query username -o tsv)"
ACR_PASS="$(az acr credential show -n "${ACR_NAME}" --query 'passwords[0].value' -o tsv)"

# ---- Create or update the Harit container app (image + env; storage attached next) ----
if az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  echo "==> [HARIT] Updating existing container app"
  az containerapp registry set \
    -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
    --server "${ACR_SERVER}" --username "${ACR_USER}" --password "${ACR_PASS}" -o none

  az containerapp secret set \
    -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
    --secrets \
      groww-totp-token="${GROWW_TOTP_TOKEN}" \
      groww-totp-secret="${GROWW_TOTP_SECRET}" \
      mcp-bearer-token="${MCP_BEARER_TOKEN}" \
      claude-routine-token="${CLAUDE_ROUTINE_TOKEN}" -o none

  az containerapp update \
    -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
    --image "${IMAGE}" \
    --revision-suffix "v$(date +%s)" \
    --set-env-vars \
      MCP_TRANSPORT=streamable-http \
      PORT=8080 \
      GROWW_TOTP_TOKEN=secretref:groww-totp-token \
      GROWW_TOTP_SECRET=secretref:groww-totp-secret \
      MCP_BEARER_TOKEN=secretref:mcp-bearer-token \
      ROUTINE_SCHEDULER_ENABLED="${ROUTINE_SCHEDULER_ENABLED}" \
      CLAUDE_ROUTINE_URL="${CLAUDE_ROUTINE_URL}" \
      CLAUDE_ROUTINE_TOKEN=secretref:claude-routine-token \
      ROUTINE_EXTRA_TEXT="${ROUTINE_EXTRA_TEXT}" \
      ROUTINE_TIMEZONE="${ROUTINE_TIMEZONE}" \
      MCP_DATA_DB_PATH="${STORAGE_MOUNT_PATH}/mcpdata.db" \
      ADMIN_DB_PATH="${STORAGE_MOUNT_PATH}/admin.db" \
      DB_SNAPSHOT_ENABLED=true \
      DB_SNAPSHOT_INTERVAL_SECONDS="${DB_SNAPSHOT_INTERVAL_SECONDS}" -o none
else
  echo "==> [HARIT] Creating container app"
  az containerapp create \
    -n "${CONTAINERAPP_NAME}" \
    -g "${AZURE_RESOURCE_GROUP}" \
    --environment "${CONTAINERAPPS_ENV}" \
    --image "${IMAGE}" \
    --registry-server "${ACR_SERVER}" \
    --registry-username "${ACR_USER}" \
    --registry-password "${ACR_PASS}" \
    --target-port 8080 \
    --ingress external \
    --transport auto \
    --min-replicas 1 \
    --max-replicas 1 \
    --cpu 0.5 --memory 1.0Gi \
    --secrets \
      groww-totp-token="${GROWW_TOTP_TOKEN}" \
      groww-totp-secret="${GROWW_TOTP_SECRET}" \
      mcp-bearer-token="${MCP_BEARER_TOKEN}" \
      claude-routine-token="${CLAUDE_ROUTINE_TOKEN}" \
    --env-vars \
      MCP_TRANSPORT=streamable-http \
      PORT=8080 \
      GROWW_TOTP_TOKEN=secretref:groww-totp-token \
      GROWW_TOTP_SECRET=secretref:groww-totp-secret \
      MCP_BEARER_TOKEN=secretref:mcp-bearer-token \
      ROUTINE_SCHEDULER_ENABLED="${ROUTINE_SCHEDULER_ENABLED}" \
      CLAUDE_ROUTINE_URL="${CLAUDE_ROUTINE_URL}" \
      CLAUDE_ROUTINE_TOKEN=secretref:claude-routine-token \
      ROUTINE_EXTRA_TEXT="${ROUTINE_EXTRA_TEXT}" \
      ROUTINE_TIMEZONE="${ROUTINE_TIMEZONE}" \
      MCP_DATA_DB_PATH="${STORAGE_MOUNT_PATH}/mcpdata.db" \
      ADMIN_DB_PATH="${STORAGE_MOUNT_PATH}/admin.db" \
      DB_SNAPSHOT_ENABLED=true \
      DB_SNAPSHOT_INTERVAL_SECONDS="${DB_SNAPSHOT_INTERVAL_SECONDS}" -o none
fi

# ---- Attach the Azure Files volume (durable storage, isolated per env) ----
#
# Same rationale as deploy.sh: SQLite cannot run on Azure Files SMB, so DBs run
# on local disk and are snapshotted here. See src/growmcp/dbsync.py.
ATTACH_STORAGE="${ATTACH_STORAGE:-true}"
STORAGE_NAME="groww-harit-data"
STORAGE_TYPE="${STORAGE_TYPE:-AzureFile}"

if [[ "${ATTACH_STORAGE}" != "true" ]]; then
  echo "==> Storage volume NOT attached (ATTACH_STORAGE=false)."
  echo "    Data in ${STORAGE_MOUNT_PATH} is EPHEMERAL and lost on restart."
else
  echo "==> Attaching Harit storage volume (${STORAGE_TYPE})"

  az containerapp env storage set \
    -n "${CONTAINERAPPS_ENV}" -g "${AZURE_RESOURCE_GROUP}" \
    --storage-name "${STORAGE_NAME}" \
    -a "${STORAGE_ACCOUNT}" \
    -k "${STORAGE_KEY}" \
    -f "${STORAGE_SHARE}" \
    --access-mode ReadWrite -o none

  HAS_VOLUME="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
    --query "length(properties.template.volumes[?name=='${STORAGE_NAME}'] || \`[]\`)" -o tsv 2>/dev/null || echo 0)"

  if [[ "${HAS_VOLUME}" == "0" || -z "${HAS_VOLUME}" ]]; then
    SPEC_FILE="$(mktemp -t acaspec-harit).json"
    az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o json \
      | jq --arg name "${STORAGE_NAME}" \
           --arg mount "${STORAGE_MOUNT_PATH}" \
           --arg stype "${STORAGE_TYPE}" \
        '{properties:{template:{
            containers: [ (.properties.template.containers[0]
                            | del(.imageType))
                          + {volumeMounts: [{volumeName:$name, mountPath:$mount}]} ],
            volumes:    [ {name:$name, storageType:$stype, storageName:$name} ],
            scale:      {minReplicas:1, maxReplicas:1}
        }}}' > "${SPEC_FILE}"

    az containerapp update \
      -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
      --yaml "${SPEC_FILE}" -o none
    rm -f "${SPEC_FILE}"

    ATTACHED="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
      --query "length(properties.template.volumes[?name=='${STORAGE_NAME}'] || \`[]\`)" -o tsv 2>/dev/null || echo 0)"
    if [[ "${ATTACHED}" == "0" ]]; then
      echo "ERROR: Harit storage volume was NOT attached (ARM ignored the template)." >&2
      exit 1
    fi
    echo "==> Harit storage volume attached to ${CONTAINERAPP_NAME}."
  else
    echo "==> Harit storage volume already attached."
  fi
fi

FQDN="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" --query properties.configuration.ingress.fqdn -o tsv)"

echo ""
echo "======================================================================"
echo " HARIT deployment complete."
echo ""
echo "  >>> Harit static egress IP to whitelist with Groww:"
echo "        ${EGRESS_IP}"
echo "      (This is SEPARATE from Navodit's egress IP.)"
echo ""
echo "  MCP endpoint (Streamable HTTP):"
echo "    https://${FQDN}/mcp"
echo ""
echo "  Health check:"
echo "    curl https://${FQDN}/health"
echo ""
echo "  Admin console (manage scheduler + run history + stored data):"
echo "    https://${FQDN}/admin"
echo ""
if [[ "${ATTACH_STORAGE}" == "true" ]]; then
echo "  Storage: PERSISTENT (snapshot every ${DB_SNAPSHOT_INTERVAL_SECONDS}s to"
echo "    ${STORAGE_ACCOUNT}/${STORAGE_SHARE}). An ungraceful kill can lose up to"
echo "    ${DB_SNAPSHOT_INTERVAL_SECONDS}s of writes; a graceful stop loses nothing."
else
echo "  !! Data is EPHEMERAL - routines, run history and stored documents are"
echo "     LOST on restart/redeploy (ATTACH_STORAGE=false)."
fi
echo ""
echo "  Add to Claude.ai (Settings -> Connectors -> Add custom connector):"
echo "    URL:  https://${FQDN}/mcp        <-- plain URL, NO ?token"
echo ""
echo "    Claude uses OAuth. After you click Connect it opens a browser login;"
echo "    enter the shared secret (MCP_BEARER_TOKEN) to authorize:"
echo "        ${MCP_BEARER_TOKEN}"
echo ""
echo "  Other clients (curl / MCP Inspector / Claude Desktop) may still use:"
echo "    https://${FQDN}/mcp?token=${MCP_BEARER_TOKEN}"
echo "    (or header: Authorization: Bearer ${MCP_BEARER_TOKEN})"
echo "======================================================================"