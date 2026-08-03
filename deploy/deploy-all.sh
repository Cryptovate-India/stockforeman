#!/usr/bin/env bash
#
# Deploy the Groww MCP server to BOTH environments (Navodit + Harit).
#
# Strategy (without modifying deploy.sh at all):
#   1. Deploy Navodit with the existing deploy.sh — which builds the image once
#      into the shared ACR and deploys Navodit.
#   2. Deploy Harit with deploy-harit.sh --skip-build — reuses the image that
#      was just built, deploys Harit.
#
# Both container apps pull the SAME `growwmcp:latest` image, so the code is
# always identical. Only per-environment config differs (Groww account, Claude
# account, bearer token, storage, egress IP).
#
# Prerequisites:
#   - deploy/.env            exists + filled (Navodit)
#   - deploy/.env.harit      exists + filled (Harit)
#   - az login, containerapp extension (see deploy/README.md)
#
# Usage:
#   ./deploy/deploy-all.sh
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ---- Pre-flight checks ----
if [[ ! -f "${SCRIPT_DIR}/.env" ]]; then
  echo "ERROR: ${SCRIPT_DIR}/.env not found." >&2
  echo "  Copy deploy/.env.example to deploy/.env and fill it in (Navodit)." >&2
  exit 1
fi

if [[ ! -f "${SCRIPT_DIR}/.env.harit" ]]; then
  echo "ERROR: ${SCRIPT_DIR}/.env.harit not found." >&2
  echo "  Copy deploy/.env.harit.example to deploy/.env.harit and fill it in (Harit)." >&2
  exit 1
fi

echo ""
echo "======================================================================"
echo " Deploying to BOTH environments (Navodit + Harit)"
echo "======================================================================"
echo ""

# 1) Build image + deploy Navodit using the ORIGINAL deploy.sh (unchanged).
echo "==> Step 1/2: Deploying Navodit (deploy.sh builds the image once)"
"${SCRIPT_DIR}/deploy.sh"

echo ""
echo "==> Step 2/2: Deploying Harit (reusing the image just built, --skip-build)"
"${SCRIPT_DIR}/deploy-harit.sh" --skip-build

echo ""
echo "======================================================================"
echo " BOTH environments deployed successfully."
echo "  - Navodit: see output above for its endpoint + egress IP"
echo "  - Harit:   see output above for its endpoint + egress IP"
echo ""
echo "  Reminder: whitelist BOTH egress IPs with Groww (they are different)."
echo "======================================================================"