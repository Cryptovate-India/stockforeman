#!/usr/bin/env bash
#
# Deploy the Groww MCP server to Azure Container Apps.
#
# This deploy ALWAYS provisions a static egress IP (Public IP + NAT Gateway on a
# VNet-integrated environment) so the outbound IP calling Groww is fixed and can
# be whitelisted. The static Public IP is printed at the end.
#
# Prerequisites:
#   - az CLI logged in:            az login
#   - containerapp extension:      az extension add --name containerapp --upgrade
#   - providers registered:        az provider register -n Microsoft.App
#                                   az provider register -n Microsoft.OperationalInsights
#                                   az provider register -n Microsoft.Network
#   - deploy/.env filled in (copy from deploy/.env.example)

#
# Usage:
#   cd <repo root>            # (the growwmcp repo, where pyproject.toml lives)
#   ./deploy/deploy.sh
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# ---- Load config ----
if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
  set +a
else
  echo "ERROR: ${SCRIPT_DIR}/.env not found. Copy .env.example to .env and fill it in." >&2
  exit 1
fi

: "${GROWW_TOTP_TOKEN:?set GROWW_TOTP_TOKEN in deploy/.env}"
: "${GROWW_TOTP_SECRET:?set GROWW_TOTP_SECRET in deploy/.env}"
: "${MCP_BEARER_TOKEN:?set MCP_BEARER_TOKEN in deploy/.env}"

# ---- Claude routine background worker (in-process scheduler) ----
# Fires the Claude routine every 10 min, 09:00-15:30 IST, weekdays.
ROUTINE_SCHEDULER_ENABLED="${ROUTINE_SCHEDULER_ENABLED:-true}"
CLAUDE_ROUTINE_URL="${CLAUDE_ROUTINE_URL:-https://api.anthropic.com/v1/claude_code/routines/trig_01EEvbdi88evHYFApjuGTUaq/fire}"
ROUTINE_EXTRA_TEXT="${ROUTINE_EXTRA_TEXT:-Scheduled trigger from Groww MCP container.}"
ROUTINE_TIMEZONE="${ROUTINE_TIMEZONE:-Asia/Kolkata}"
: "${CLAUDE_ROUTINE_TOKEN:?set CLAUDE_ROUTINE_TOKEN in deploy/.env}"


AZURE_LOCATION="${AZURE_LOCATION:-centralindia}"
AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-groww-mcp-rg}"
ACR_NAME="${ACR_NAME:-growwmcpacr}"
CONTAINERAPPS_ENV="${CONTAINERAPPS_ENV:-groww-mcp-env}"
CONTAINERAPP_NAME="${CONTAINERAPP_NAME:-groww-mcp}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
IMAGE="${ACR_NAME}.azurecr.io/growwmcp:${IMAGE_TAG}"

# ---- Azure Files share (durable storage for both SQLite DBs) ----
# Mounted at STORAGE_MOUNT_PATH. Note the DBs do not *run* there - see the
# ATTACH_STORAGE comment further down for why, and growmcp/dbsync.py.
STORAGE_ACCOUNT="${STORAGE_ACCOUNT:-growwmcpsa}"
STORAGE_SHARE="${STORAGE_SHARE:-groww-admin-data}"
STORAGE_MOUNT_PATH="${STORAGE_MOUNT_PATH:-/app/data}"

# How often the local SQLite files are copied back to the share. This is also
# the worst-case data-loss window if the container is killed ungracefully.
DB_SNAPSHOT_INTERVAL_SECONDS="${DB_SNAPSHOT_INTERVAL_SECONDS:-10}"

# ---- Static egress (NAT Gateway) networking ----
# Gives the app a GUARANTEED fixed outbound IP to whitelist with Groww.
VNET_NAME="${VNET_NAME:-groww-mcp-vnet}"
SUBNET_NAME="${SUBNET_NAME:-aca-infra}"
VNET_CIDR="${VNET_CIDR:-10.20.0.0/16}"
SUBNET_CIDR="${SUBNET_CIDR:-10.20.0.0/23}"      # /23 is safe for ACA env subnets
PUBLIC_IP_NAME="${PUBLIC_IP_NAME:-groww-egress-pip}"
NAT_GATEWAY_NAME="${NAT_GATEWAY_NAME:-groww-egress-nat}"

if [[ -n "${AZURE_SUBSCRIPTION:-}" ]]; then

  az account set --subscription "${AZURE_SUBSCRIPTION}"
fi

echo "==> Subscription: $(az account show --query name -o tsv)"
echo "==> Region:       ${AZURE_LOCATION}"
echo "==> Resource grp: ${AZURE_RESOURCE_GROUP}"
echo "==> ACR:          ${ACR_NAME}"
echo "==> Container App: ${CONTAINERAPP_NAME}"

# ---- Resource group ----
az group create -n "${AZURE_RESOURCE_GROUP}" -l "${AZURE_LOCATION}" -o none

# ---- Azure Container Registry ----
if ! az acr show -n "${ACR_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  az acr create -n "${ACR_NAME}" -g "${AZURE_RESOURCE_GROUP}" --sku Basic --admin-enabled true -o none
fi

# ---- Build image in ACR (no local Docker needed) ----
echo "==> Building image in ACR: ${IMAGE}"
az acr build \
  --registry "${ACR_NAME}" \
  --image "growwmcp:${IMAGE_TAG}" \
  --file "${REPO_ROOT}/deploy/Dockerfile" \
  "${REPO_ROOT}"

# ---- Azure Storage account + Files share (created, mounted only if opted in) ----
echo "==> Ensuring Azure Files share for admin data"
az storage account show -n "${STORAGE_ACCOUNT}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null || \
  az storage account create \
    -n "${STORAGE_ACCOUNT}" -g "${AZURE_RESOURCE_GROUP}" -l "${AZURE_LOCATION}" \
    --sku Standard_LRS --kind StorageV2 --allow-blob-public-access false -o none

STORAGE_KEY="$(az storage account keys list -n "${STORAGE_ACCOUNT}" -g "${AZURE_RESOURCE_GROUP}" --query '[0].value' -o tsv)"

az storage share create \
  --account-name "${STORAGE_ACCOUNT}" --account-key "${STORAGE_KEY}" \
  --name "${STORAGE_SHARE}" -o none 2>/dev/null || true

# ---- Static egress: Public IP + NAT Gateway + VNet/subnet (idempotent) ----
echo "==> Ensuring static egress networking (NAT Gateway)"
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

# Create the subnet (delegated to Container Apps + attached to the NAT gateway);
# if it already exists, just ensure the NAT gateway association.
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
echo "==> Static egress IP: ${EGRESS_IP}"

# ---- Container Apps environment (VNet-integrated for static egress) ----
if ! az containerapp env show -n "${CONTAINERAPPS_ENV}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  az containerapp env create \
    -n "${CONTAINERAPPS_ENV}" \
    -g "${AZURE_RESOURCE_GROUP}" \
    -l "${AZURE_LOCATION}" \
    --infrastructure-subnet-resource-id "${SUBNET_ID}" -o none
fi


# ---- ACR credentials for the container app to pull ----
ACR_SERVER="$(az acr show -n "${ACR_NAME}" -g "${AZURE_RESOURCE_GROUP}" --query loginServer -o tsv)"
ACR_USER="$(az acr credential show -n "${ACR_NAME}" --query username -o tsv)"
ACR_PASS="$(az acr credential show -n "${ACR_NAME}" --query 'passwords[0].value' -o tsv)"

# ---- Create or update the container app (image + env; storage attached next) ----
if az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  echo "==> Updating existing container app"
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
  echo "==> Creating container app"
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

# ---- Attach the Azure Files volume (durable storage) ----
#
# IMPORTANT: the SQLite databases do NOT run on this mount.
#
# SQLite cannot operate on Azure Files SMB - SMB does not honour the byte-range
# locks it needs, so the first write fails with
#     sqlite3.OperationalError: database is locked
# and the container crash-loops. Verified in production on 2026-08-02: mounting
# the share left a 0-byte admin.db behind, exactly the signature of SQLite
# creating the file and then failing to write it.
#
# Plain file I/O on the same share works fine, so the app runs SQLite on local
# disk and snapshots the .db files here instead (DB_SNAPSHOT_ENABLED above; see
# src/growmcp/dbsync.py). This mount is therefore a snapshot target, not a live
# database directory - which is what makes it safe to attach.
#
# Historical note: this used to be attached with a REST PATCH that *silently did
# nothing* - ARM drops `template.volumes` on PATCH, and a partial container body
# is rejected with `ContainerAppImageRequired`. Because the mount never actually
# happened, admin.db was quietly ephemeral (routines + run history lost on every
# restart) while the README claimed otherwise, and the SQLite/SMB problem stayed
# hidden. Hence the explicit verification below.
#
# Set ATTACH_STORAGE=false to run without persistence (data lost on restart).
ATTACH_STORAGE="${ATTACH_STORAGE:-true}"
STORAGE_NAME="groww-admin-data"
STORAGE_TYPE="${STORAGE_TYPE:-AzureFile}"

if [[ "${ATTACH_STORAGE}" != "true" ]]; then
  echo "==> Storage volume NOT attached (ATTACH_STORAGE=false)."
  echo "    Data in ${STORAGE_MOUNT_PATH} is EPHEMERAL and lost on restart."
else
  echo "==> Attaching storage volume (${STORAGE_TYPE})"

  az containerapp env storage set \
    -n "${CONTAINERAPPS_ENV}" -g "${AZURE_RESOURCE_GROUP}" \
    --storage-name "${STORAGE_NAME}" \
    -a "${STORAGE_ACCOUNT}" \
    -k "${STORAGE_KEY}" \
    -f "${STORAGE_SHARE}" \
    --access-mode ReadWrite -o none

  # Attach via `az containerapp update --yaml`, NOT a REST PATCH.
  #
  # ARM silently ignores `template.volumes` on PATCH (returns 200, changes
  # nothing), so the volume never appears. The CLI's --yaml path applies the
  # template correctly.
  #
  # `template.containers` is REPLACED wholesale, so the container object must be
  # sent complete or env/resources/image are wiped. We therefore read the live
  # container and only add volumeMounts to it. `imageType` is read-only on GET
  # and rejected on write, so it is stripped.
  HAS_VOLUME="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
    --query "length(properties.template.volumes[?name=='${STORAGE_NAME}'] || \`[]\`)" -o tsv 2>/dev/null || echo 0)"

  if [[ "${HAS_VOLUME}" == "0" || -z "${HAS_VOLUME}" ]]; then
    SPEC_FILE="$(mktemp -t acaspec).json"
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

    # Verify it actually applied - the old REST PATCH failed silently here.
    ATTACHED="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" \
      --query "length(properties.template.volumes[?name=='${STORAGE_NAME}'] || \`[]\`)" -o tsv 2>/dev/null || echo 0)"
    if [[ "${ATTACHED}" == "0" ]]; then
      echo "ERROR: storage volume was NOT attached (ARM ignored the template)." >&2
      exit 1
    fi
    echo "==> Storage volume attached to ${CONTAINERAPP_NAME}."
  else
    echo "==> Storage volume already attached."
  fi
fi

FQDN="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" --query properties.configuration.ingress.fqdn -o tsv)"

echo ""
echo "======================================================================"
echo " Deployment complete."
echo ""
echo "  >>> Static egress IP to whitelist with Groww:"
echo "        ${EGRESS_IP}"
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
