#!/usr/bin/env bash
#
# Give the Groww MCP app a GUARANTEED static outbound (egress) IP by routing
# its traffic through a NAT Gateway with a dedicated Standard Public IP.
#
# Azure Container Apps "Consumption-only" environments do NOT have a stable
# outbound IP. A stable egress IP requires a VNet-integrated environment whose
# subnet is associated with a NAT Gateway. Because you cannot add a VNet to an
# existing environment, this script creates a NEW VNet-integrated environment
# and re-creates the app in it (same image + secrets). The public endpoint
# (FQDN) will change.
#
# The static Public IP printed at the end is the address to whitelist with Groww.
#
# Usage:
#   cd <repo root>
#   ./deploy/setup_static_egress.sh
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.env"
  set +a
else
  echo "ERROR: ${SCRIPT_DIR}/.env not found." >&2
  exit 1
fi

: "${GROWW_TOTP_TOKEN:?set GROWW_TOTP_TOKEN in deploy/.env}"
: "${GROWW_TOTP_SECRET:?set GROWW_TOTP_SECRET in deploy/.env}"
: "${MCP_BEARER_TOKEN:?set MCP_BEARER_TOKEN in deploy/.env}"

AZURE_LOCATION="${AZURE_LOCATION:-centralindia}"
AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-groww-mcp-rg}"
ACR_NAME="${ACR_NAME:-growwmcpacr}"
CONTAINERAPP_NAME="${CONTAINERAPP_NAME:-groww-mcp}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
IMAGE="${ACR_NAME}.azurecr.io/growwmcp:${IMAGE_TAG}"

# ---- Admin console persistence (Azure Files share) ----
STORAGE_ACCOUNT="${STORAGE_ACCOUNT:-growwmcpsa}"
STORAGE_SHARE="${STORAGE_SHARE:-groww-admin-data}"
STORAGE_MOUNT_PATH="${STORAGE_MOUNT_PATH:-/app/data}"

# ---- New networking resource names ----
VNET_NAME="${VNET_NAME:-groww-mcp-vnet}"
SUBNET_NAME="${SUBNET_NAME:-aca-infra}"
VNET_CIDR="${VNET_CIDR:-10.20.0.0/16}"
SUBNET_CIDR="${SUBNET_CIDR:-10.20.0.0/23}"      # /23 is safe for ACA env subnets
PUBLIC_IP_NAME="${PUBLIC_IP_NAME:-groww-egress-pip}"
NAT_GATEWAY_NAME="${NAT_GATEWAY_NAME:-groww-egress-nat}"
# New VNet-integrated environment (cannot reuse the old Consumption-only one)
CONTAINERAPPS_ENV_VNET="${CONTAINERAPPS_ENV_VNET:-groww-mcp-vnet-env}"

if [[ -n "${AZURE_SUBSCRIPTION:-}" ]]; then
  az account set --subscription "${AZURE_SUBSCRIPTION}"
fi

echo "==> Subscription: $(az account show --query name -o tsv)"
echo "==> Region:       ${AZURE_LOCATION}"
echo "==> Resource grp: ${AZURE_RESOURCE_GROUP}"

# Ensure the Network provider is registered.
az provider register -n Microsoft.Network --wait -o none

# ---- 1. Static Public IP (this is the IP you give Groww) ----
echo "==> Creating static Public IP: ${PUBLIC_IP_NAME}"
az network public-ip create \
  -g "${AZURE_RESOURCE_GROUP}" -n "${PUBLIC_IP_NAME}" \
  -l "${AZURE_LOCATION}" \
  --sku Standard --allocation-method Static -o none

EGRESS_IP="$(az network public-ip show -g "${AZURE_RESOURCE_GROUP}" -n "${PUBLIC_IP_NAME}" --query ipAddress -o tsv)"

# ---- 2. NAT Gateway using that Public IP ----
echo "==> Creating NAT Gateway: ${NAT_GATEWAY_NAME}"
az network nat gateway create \
  -g "${AZURE_RESOURCE_GROUP}" -n "${NAT_GATEWAY_NAME}" \
  -l "${AZURE_LOCATION}" \
  --public-ip-addresses "${PUBLIC_IP_NAME}" \
  --idle-timeout 10 -o none

# ---- 3. VNet + delegated subnet, associated with the NAT Gateway ----
echo "==> Creating VNet ${VNET_NAME} and subnet ${SUBNET_NAME}"
if ! az network vnet show -g "${AZURE_RESOURCE_GROUP}" -n "${VNET_NAME}" -o none 2>/dev/null; then
  az network vnet create \
    -g "${AZURE_RESOURCE_GROUP}" -n "${VNET_NAME}" \
    -l "${AZURE_LOCATION}" \
    --address-prefixes "${VNET_CIDR}" -o none
fi

az network vnet subnet create \
  -g "${AZURE_RESOURCE_GROUP}" --vnet-name "${VNET_NAME}" -n "${SUBNET_NAME}" \
  --address-prefixes "${SUBNET_CIDR}" \
  --delegations Microsoft.App/environments \
  --nat-gateway "${NAT_GATEWAY_NAME}" -o none

SUBNET_ID="$(az network vnet subnet show -g "${AZURE_RESOURCE_GROUP}" --vnet-name "${VNET_NAME}" -n "${SUBNET_NAME}" --query id -o tsv)"

# ---- 4. New VNet-integrated Container Apps environment ----
echo "==> Creating VNet-integrated Container Apps env: ${CONTAINERAPPS_ENV_VNET}"
if ! az containerapp env show -n "${CONTAINERAPPS_ENV_VNET}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  az containerapp env create \
    -n "${CONTAINERAPPS_ENV_VNET}" \
    -g "${AZURE_RESOURCE_GROUP}" \
    -l "${AZURE_LOCATION}" \
    --infrastructure-subnet-resource-id "${SUBNET_ID}" -o none
fi

# ---- 5. Re-create the app in the new environment ----
ACR_SERVER="$(az acr show -n "${ACR_NAME}" -g "${AZURE_RESOURCE_GROUP}" --query loginServer -o tsv)"
ACR_USER="$(az acr credential show -n "${ACR_NAME}" --query username -o tsv)"
ACR_PASS="$(az acr credential show -n "${ACR_NAME}" --query 'passwords[0].value' -o tsv)"

# Container app names are unique per resource group, so remove the old app
# (in the Consumption env) before recreating it in the VNet env.
if az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" -o none 2>/dev/null; then
  CURRENT_ENV_ID="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" --query properties.environmentId -o tsv)"
  NEW_ENV_ID="$(az containerapp env show -n "${CONTAINERAPPS_ENV_VNET}" -g "${AZURE_RESOURCE_GROUP}" --query id -o tsv)"
  if [[ "${CURRENT_ENV_ID}" != "${NEW_ENV_ID}" ]]; then
    echo "==> Deleting old app '${CONTAINERAPP_NAME}' (in non-VNet env) to migrate it"
    az containerapp delete -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" --yes -o none
  fi
fi

echo "==> Creating container app in VNet env"
az containerapp create \
  -n "${CONTAINERAPP_NAME}" \
  -g "${AZURE_RESOURCE_GROUP}" \
  --environment "${CONTAINERAPPS_ENV_VNET}" \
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
    claude-routine-token="${CLAUDE_ROUTINE_TOKEN:-}" \
  --env-vars \
    MCP_TRANSPORT=streamable-http \
    PORT=8080 \
    GROWW_TOTP_TOKEN=secretref:groww-totp-token \
    GROWW_TOTP_SECRET=secretref:groww-totp-secret \
    MCP_BEARER_TOKEN=secretref:mcp-bearer-token \
    ROUTINE_SCHEDULER_ENABLED="${ROUTINE_SCHEDULER_ENABLED:-true}" \
    CLAUDE_ROUTINE_URL="${CLAUDE_ROUTINE_URL:-https://api.anthropic.com/v1/claude_code/routines/trig_01EEvbdi88evHYFApjuGTUaq/fire}" \
    CLAUDE_ROUTINE_TOKEN=secretref:claude-routine-token \
    ROUTINE_EXTRA_TEXT="${ROUTINE_EXTRA_TEXT:-Scheduled trigger from Groww MCP container.}" \
    ROUTINE_TIMEZONE="${ROUTINE_TIMEZONE:-Asia/Kolkata}" \
  --storage-mount \
    "${STORAGE_ACCOUNT}/${STORAGE_SHARE}=${STORAGE_MOUNT_PATH}" -o none

FQDN="$(az containerapp show -n "${CONTAINERAPP_NAME}" -g "${AZURE_RESOURCE_GROUP}" --query properties.configuration.ingress.fqdn -o tsv)"

echo ""
echo "======================================================================"
echo " Static egress configured."
echo ""
echo "  >>> Give THIS IP to Groww (outbound / API whitelist):"
echo "        ${EGRESS_IP}"
echo ""
echo "  New MCP endpoint (Streamable HTTP):"
echo "        https://${FQDN}/mcp"
echo ""
echo "  Health check:"
echo "        curl https://${FQDN}/health"
echo ""
echo "  Admin console (manage scheduler + run history):"
echo "        https://${FQDN}/admin"
echo ""
echo "  Update your Claude connector URL to:"
echo "        https://${FQDN}/mcp?token=${MCP_BEARER_TOKEN}"
echo "======================================================================"
