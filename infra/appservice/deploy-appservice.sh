#!/usr/bin/env bash
# KT Landing Zone & Shared MSP Infrastructure — Contributor-only, zero-Storage-write, idempotent/resumable
# Azure App Service (Linux) deployment script (Bash) for AzBrief Enterprise.
set -euo pipefail

APP_SLUG="azbrief"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ROOT="$(cd "$HERE/../.." 2>/dev/null && pwd || true)"
if [ -n "$CANDIDATE_ROOT" ] && { [ -f "$CANDIDATE_ROOT/pyproject.toml" ] || [ -f "$CANDIDATE_ROOT/requirements.txt" ]; }; then
  ROOT="$CANDIDATE_ROOT"
else
  ROOT=""
fi

PY_HELPER=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then PY_HELPER="$cand"; break; fi
done

CONFIG_FILE=""
NAME=""
RESOURCE_GROUP=""
LOCATION=""
SUBSCRIPTION_ID=""
EXISTING_PLAN_ID=""
MANAGED_IDENTITY_NAME=""
EXISTING_MI_ID=""
PLAN_SKU="P0v3"
EXISTING_KV_ID=""
EXISTING_STORAGE_ID=""
EXISTING_LAW_ID=""
STORAGE_NAMESPACE=""
WEBAPP_PUBLIC_ACCESS="Disabled"
ALLOWED_IP_CIDRS=""
AUTO_DISCOVER_SHARED="false"
WHAT_IF_ONLY=0
TARGET_SUBSCRIPTION_IDS=""
FOUNDRY_ENDPOINT=""
FOUNDRY_AGENT_NAME="azbrief-analysis-hosted"
FOUNDRY_AGENT_VERSION=""
SCHEDULE_CRON="0 2 * * *"
ENABLE_MAIL="false"
EMAIL_SENDER=""
EMAIL_RECIPIENT=""
MAIL_LOGIC_SECRET="shared-mail-relay-callback-url"
VNET_SUBNET_ID=""
VNET_SUBNET_NAME=""
VNET_SUBNET_PREFIX=""
VNET_ROUTE_ALL="false"
PE_SUBNET_ID=""
PE_RESOURCE_GROUP=""
ENABLE_WEBAPP_PE="true"
CREATE_MISSING_SHARED_PES="true"
RESOURCE_SCOPED_RBAC="true"
PYTHON_VERSION="3.12"
AUTH_PROVIDER="password"
USE_KV_SECRET="false"
ADMIN_USERNAME="admin"
ADMIN_PASSWORD_HASH="scrypt:32768:8:3:6BICPs0umHl3OTzNk91yeg:QPce6VZ1MXMvPuUwoP1-pvUYUIfcuwNmvLevjSBd6h8"
ADMIN_PASSWORD=""
ROTATE_PASSWORD=0
ENTRA_TENANT_ID=""
ENTRA_CLIENT_ID=""
OPERATOR_OBJECT_IDS=""
ORYX_BUILD=0
PUBLIC_STORAGE=0
PACKAGE_PATH=""
PACKAGE_URI=""
SKIP_BUILD=0
ASSIGN_RBAC=0
SKIP_RBAC=0
EXTRA_TAGS_JSON="{}"

while [ $# -gt 0 ]; do
  case "$1" in
    --config|-c) CONFIG_FILE="$2"; shift 2 ;;
    --name|-n) NAME="$2"; shift 2 ;;
    --resource-group|-g) RESOURCE_GROUP="$2"; shift 2 ;;
    --location|-l) LOCATION="$2"; shift 2 ;;
    --subscription|-s) SUBSCRIPTION_ID="$2"; shift 2 ;;
    --app-service-plan) EXISTING_PLAN_ID="$2"; shift 2 ;;
    --sku) PLAN_SKU="$2"; shift 2 ;;
    --managed-identity-name) MANAGED_IDENTITY_NAME="$2"; shift 2 ;;
    --existing-managed-identity-id) EXISTING_MI_ID="$2"; shift 2 ;;
    --key-vault) EXISTING_KV_ID="$2"; shift 2 ;;
    --storage-account) EXISTING_STORAGE_ID="$2"; shift 2 ;;
    --log-analytics|--log-analytics-workspace) EXISTING_LAW_ID="$2"; shift 2 ;;
    --webapp-public-access) WEBAPP_PUBLIC_ACCESS="$2"; shift 2 ;;
    --allowed-ips|--allowed-ip-cidrs) ALLOWED_IP_CIDRS="$2"; shift 2 ;;
    --auto-discover-shared) AUTO_DISCOVER_SHARED="true"; shift ;;
    --what-if) WHAT_IF_ONLY=1; shift ;;
    --target-subscriptions) TARGET_SUBSCRIPTION_IDS="$2"; shift 2 ;;
    --foundry-endpoint) FOUNDRY_ENDPOINT="$2"; shift 2 ;;
    --foundry-agent-name) FOUNDRY_AGENT_NAME="$2"; shift 2 ;;
    --foundry-agent-version) FOUNDRY_AGENT_VERSION="$2"; shift 2 ;;
    --schedule-cron) SCHEDULE_CRON="$2"; shift 2 ;;
    --enable-mail) ENABLE_MAIL="true"; shift ;;
    --email-sender) EMAIL_SENDER="$2"; shift 2 ;;
    --email-recipient) EMAIL_RECIPIENT="$2"; shift 2 ;;
    --mail-logicapp-secret-name) MAIL_LOGIC_SECRET="$2"; shift 2 ;;
    --vnet-subnet-id) VNET_SUBNET_ID="$2"; shift 2 ;;
    --vnet-subnet-name) VNET_SUBNET_NAME="$2"; shift 2 ;;
    --vnet-subnet-prefix) VNET_SUBNET_PREFIX="$2"; shift 2 ;;
    --vnet-route-all) VNET_ROUTE_ALL="true"; shift ;;
    --pe-subnet-id) PE_SUBNET_ID="$2"; shift 2 ;;
    --disable-webapp-pe) ENABLE_WEBAPP_PE="false"; shift ;;
    --no-missing-shared-pes) CREATE_MISSING_SHARED_PES="false"; shift ;;
    --python-version) PYTHON_VERSION="$2"; shift 2 ;;
    --auth-provider) AUTH_PROVIDER="$2"; shift 2 ;;
    --use-keyvault-secret) USE_KV_SECRET="true"; shift ;;
    --admin-username) ADMIN_USERNAME="$2"; shift 2 ;;
    --admin-password-hash) ADMIN_PASSWORD_HASH="$2"; shift 2 ;;
    --admin-password) ADMIN_PASSWORD="$2"; shift 2 ;;
    --rotate-admin-password) ROTATE_PASSWORD=1; shift ;;
    --entra-tenant-id) ENTRA_TENANT_ID="$2"; shift 2 ;;
    --entra-client-id) ENTRA_CLIENT_ID="$2"; shift 2 ;;
    --operator-object-ids) OPERATOR_OBJECT_IDS="$2"; shift 2 ;;
    --package-path) PACKAGE_PATH="$2"; shift 2 ;;
    --package-uri) PACKAGE_URI="$2"; shift 2 ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    --assign-rbac) ASSIGN_RBAC=1; shift ;;
    --skip-rbac) SKIP_RBAC=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ -z "$CONFIG_FILE" ] && [ -f "$HERE/deploy.config.json" ]; then
  CONFIG_FILE="$HERE/deploy.config.json"
fi

if [ -n "$CONFIG_FILE" ]; then
  if [ ! -f "$CONFIG_FILE" ]; then echo "[ERROR] Config file not found: $CONFIG_FILE" >&2; exit 2; fi
  echo "==> Loading configuration from '$CONFIG_FILE'..."
  eval "$("$PY_HELPER" - "$CONFIG_FILE" <<'PY'
import json, re, shlex, sys
raw_lines = [ln for ln in open(sys.argv[1], encoding="utf-8").splitlines() if not re.match(r"^\s*//", ln)]
cfg = json.loads("\n".join(raw_lines))
def s(k, alt=""):
    v = cfg.get(k)
    if v in (None, "") and alt:
        v = cfg.get(alt)
    if isinstance(v, list):
        v = ",".join(str(x) for x in v if x)
    elif isinstance(v, bool):
        v = "true" if v else "false"
    return "" if v is None else str(v)

pairs = {
    "CFG_SUB": s("subscriptionId"),
    "CFG_RG": s("resourceGroup"),
    "CFG_LOC": s("location"),
    "CFG_NAME": s("webAppName", "name"),
    "CFG_PNA": s("webAppPublicNetworkAccess"),
    "CFG_ALLOWED_IPS": s("allowedIpCidrs"),
    "CFG_PY": s("pythonVersion"),
    "CFG_AUTO_DISCOVER": s("autoDiscoverShared"),
    "CFG_SKU": s("appServicePlanSku"),
    "CFG_PLAN": s("appServicePlan", "appServicePlanId"),
    "CFG_MI_NAME": s("managedIdentityName"),
    "CFG_MI_ID": s("existingManagedIdentityId", "existingManagedIdentity"),
    "CFG_ST": s("storageAccount", "storageAccountName"),
    "CFG_KV": s("keyVault", "keyVaultName"),
    "CFG_LAW": s("logAnalyticsWorkspace", "logAnalyticsWorkspaceId"),
    "CFG_NS": s("storageNamespace"),
    "CFG_VNET_SBN": s("vnetIntegrationSubnetId"),
    "CFG_VNET_SBN_NAME": s("vnetIntegrationSubnetName"),
    "CFG_VNET_SBN_PFX": s("vnetIntegrationSubnetPrefix"),
    "CFG_VNET_ROUTE_ALL": s("vnetRouteAllEnabled"),
    "CFG_PE_SBN": s("privateEndpointSubnetId"),
    "CFG_PE_RG": s("privateEndpointResourceGroup"),
    "CFG_WEB_PE": s("enableWebAppPrivateEndpoint"),
    "CFG_SHARED_PE": s("createMissingSharedPrivateEndpoints"),
    "CFG_SCOPED_RBAC": s("resourceScopedDataPlaneRbac"),
    "CFG_TSUBS": s("targetSubscriptionIds"),
    "CFG_FD_EP": s("foundryEndpoint"),
    "CFG_FD_AG": s("foundryAgentName"),
    "CFG_FD_VER": s("foundryAgentVersion"),
    "CFG_CRON": s("scheduleCronExpression"),
    "CFG_ENABLE_MAIL": s("enableMail"),
    "CFG_MAIL_SENDER": s("emailSenderAddress"),
    "CFG_MAIL_RECIP": s("emailRecipientAddress"),
    "CFG_MAIL_SECRET": s("mailLogicAppSecretName"),
    "CFG_AUTH": s("authProvider"),
    "CFG_USE_KV_SECRET": s("useKeyVaultSecret"),
    "CFG_USER": s("adminUsername"),
    "CFG_PW_HASH": s("adminPasswordHash"),
    "CFG_TENANT": s("entraTenantId"),
    "CFG_CLIENT": s("entraClientId"),
    "CFG_OPS": s("operatorObjectIds"),
    "CFG_ASSIGN_RBAC": s("assignRoleAssignments"),
    "CFG_SKIP_RBAC": s("skipRoleAssignments"),
    "CFG_PKG": s("packagePath"),
    "CFG_PKG_URI": s("packageUri"),
    "CFG_TAGS_JSON": json.dumps({k: v for k, v in (cfg.get("tags") or {}).items() if not str(k).startswith("_")}),
}
for k, v in pairs.items():
    print(f"{k}={shlex.quote(v)}")
PY
)"
  [ -z "$SUBSCRIPTION_ID" ] && SUBSCRIPTION_ID="$CFG_SUB"
  [ -z "$RESOURCE_GROUP" ] && RESOURCE_GROUP="$CFG_RG"
  [ -z "$LOCATION" ] && LOCATION="$CFG_LOC"
  [ -z "$NAME" ] && NAME="$CFG_NAME"
  [ -n "$CFG_PNA" ] && [ "$WEBAPP_PUBLIC_ACCESS" = "Disabled" ] && WEBAPP_PUBLIC_ACCESS="$CFG_PNA"
  [ -z "$ALLOWED_IP_CIDRS" ] && ALLOWED_IP_CIDRS="$CFG_ALLOWED_IPS"
  [ -n "$CFG_PY" ] && PYTHON_VERSION="$CFG_PY"
  [ -n "$CFG_AUTO_DISCOVER" ] && [ "$AUTO_DISCOVER_SHARED" = "false" ] && AUTO_DISCOVER_SHARED="$CFG_AUTO_DISCOVER"
  [ -n "$CFG_SKU" ] && PLAN_SKU="$CFG_SKU"
  [ -z "$EXISTING_PLAN_ID" ] && EXISTING_PLAN_ID="$CFG_PLAN"
  [ -z "$MANAGED_IDENTITY_NAME" ] && MANAGED_IDENTITY_NAME="$CFG_MI_NAME"
  [ -z "$EXISTING_MI_ID" ] && EXISTING_MI_ID="$CFG_MI_ID"
  [ -z "$EXISTING_STORAGE_ID" ] && EXISTING_STORAGE_ID="$CFG_ST"
  [ -z "$EXISTING_KV_ID" ] && EXISTING_KV_ID="$CFG_KV"
  [ -z "$EXISTING_LAW_ID" ] && EXISTING_LAW_ID="$CFG_LAW"
  [ -z "$STORAGE_NAMESPACE" ] && STORAGE_NAMESPACE="$CFG_NS"
  [ -z "$VNET_SUBNET_ID" ] && VNET_SUBNET_ID="$CFG_VNET_SBN"
  [ -z "$VNET_SUBNET_NAME" ] && VNET_SUBNET_NAME="$CFG_VNET_SBN_NAME"
  [ -z "$VNET_SUBNET_PREFIX" ] && VNET_SUBNET_PREFIX="$CFG_VNET_SBN_PFX"
  [ -n "$CFG_VNET_ROUTE_ALL" ] && VNET_ROUTE_ALL="$CFG_VNET_ROUTE_ALL"
  [ -z "$PE_SUBNET_ID" ] && PE_SUBNET_ID="$CFG_PE_SBN"
  [ -z "$PE_RESOURCE_GROUP" ] && PE_RESOURCE_GROUP="$CFG_PE_RG"
  [ -n "$CFG_WEB_PE" ] && ENABLE_WEBAPP_PE="$CFG_WEB_PE"
  [ -n "$CFG_SHARED_PE" ] && CREATE_MISSING_SHARED_PES="$CFG_SHARED_PE"
  [ -n "$CFG_SCOPED_RBAC" ] && RESOURCE_SCOPED_RBAC="$CFG_SCOPED_RBAC"
  [ -z "$TARGET_SUBSCRIPTION_IDS" ] && TARGET_SUBSCRIPTION_IDS="$CFG_TSUBS"
  [ -z "$FOUNDRY_ENDPOINT" ] && FOUNDRY_ENDPOINT="$CFG_FD_EP"
  [ -n "$CFG_FD_AG" ] && FOUNDRY_AGENT_NAME="$CFG_FD_AG"
  [ -z "$FOUNDRY_AGENT_VERSION" ] && FOUNDRY_AGENT_VERSION="$CFG_FD_VER"
  [ -n "$CFG_CRON" ] && SCHEDULE_CRON="$CFG_CRON"
  [ -n "$CFG_ENABLE_MAIL" ] && ENABLE_MAIL="$CFG_ENABLE_MAIL"
  [ -z "$EMAIL_SENDER" ] && EMAIL_SENDER="$CFG_MAIL_SENDER"
  [ -z "$EMAIL_RECIPIENT" ] && EMAIL_RECIPIENT="$CFG_MAIL_RECIP"
  [ -n "$CFG_MAIL_SECRET" ] && MAIL_LOGIC_SECRET="$CFG_MAIL_SECRET"
  [ -n "$CFG_AUTH" ] && [ "$AUTH_PROVIDER" = "password" ] && AUTH_PROVIDER="$CFG_AUTH"
  [ -n "$CFG_USE_KV_SECRET" ] && USE_KV_SECRET="$CFG_USE_KV_SECRET"
  [ -n "$CFG_USER" ] && [ "$ADMIN_USERNAME" = "admin" ] && ADMIN_USERNAME="$CFG_USER"
  [ -n "$CFG_PW_HASH" ] && ADMIN_PASSWORD_HASH="$CFG_PW_HASH"
  [ -z "$ENTRA_TENANT_ID" ] && ENTRA_TENANT_ID="$CFG_TENANT"
  [ -z "$ENTRA_CLIENT_ID" ] && ENTRA_CLIENT_ID="$CFG_CLIENT"
  [ -z "$OPERATOR_OBJECT_IDS" ] && OPERATOR_OBJECT_IDS="$CFG_OPS"
  [ "$CFG_ASSIGN_RBAC" = "true" ] && ASSIGN_RBAC=1
  [ "$CFG_SKIP_RBAC" = "true" ] && SKIP_RBAC=1
  [ -z "$PACKAGE_PATH" ] && PACKAGE_PATH="$CFG_PKG"
  [ -z "$PACKAGE_URI" ] && PACKAGE_URI="$CFG_PKG_URI"
  EXTRA_TAGS_JSON="$CFG_TAGS_JSON"
fi

if [ -z "$NAME" ] || [ -z "$RESOURCE_GROUP" ]; then
  echo "Required: --name <webapp> --resource-group <rg> (or provide ./deploy.config.json)" >&2
  exit 2
fi

[ -n "$SUBSCRIPTION_ID" ] && az account set --subscription "$SUBSCRIPTION_ID"
CURRENT_SUB="$(az account show --query id -o tsv | tr -d '\r')"
TENANT_ID="$(az account show --query tenantId -o tsv | tr -d '\r')"
KT_TENANT_ID="e6c9ec09-8430-4a99-bf15-242bc089b409"
KT_STG_CLOUDWIZ_SUB_ID="85917d52-02ad-493b-a2f7-d6180b0750aa"
ALLOW_IP_RULES=0
if [ "${CURRENT_SUB,,}" = "$KT_STG_CLOUDWIZ_SUB_ID" ] || [ "${TENANT_ID,,}" != "$KT_TENANT_ID" ]; then
  ALLOW_IP_RULES=1
fi

if [[ "${RESOURCE_GROUP,,}" =~ -(common|network|ai)-[0-9]+$ ]]; then
  echo "[ERROR] Dedicated app resources must be placed in a dedicated per-app Resource Group (got shared RG '$RESOURCE_GROUP')." >&2
  exit 1
fi
if [[ "${EXISTING_STORAGE_ID,,}" =~ (^|/)staz01stgcloudwizmsprt01$ ]]; then
  echo "[ERROR] Storage Account 'staz01stgcloudwizmsprt01' is reserved exclusively for Logic App Standard runtime. Use 'staz01stgcloudwizmsp01' instead." >&2
  exit 1
fi
if [[ "${EXISTING_PLAN_ID,,}" =~ (^|/)asp-az01-stg-cloudwiz-msp-logic-01$ ]]; then
  echo "[ERROR] App Service Plan 'asp-az01-stg-cloudwiz-msp-logic-01' is reserved for Logic App Standard workflows. Use 'asp-az01-stg-cloudwiz-msp-web-01' instead." >&2
  exit 1
fi
if [ -n "$ALLOWED_IP_CIDRS" ] && [ "$ALLOW_IP_RULES" -eq 0 ]; then
  echo "[ERROR] Adding allowed IPs (allowedIpCidrs) to App Service is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($KT_STG_CLOUDWIZ_SUB_ID)." >&2
  exit 1
fi
if { [ "$ASSIGN_RBAC" -eq 0 ] || [ "$SKIP_RBAC" -eq 1 ]; } && [ "$WEBAPP_PUBLIC_ACCESS" != "Disabled" ] && [ "$ALLOW_IP_RULES" -eq 0 ]; then
  echo "[ERROR] Enabling App Service publicNetworkAccess is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($KT_STG_CLOUDWIZ_SUB_ID)." >&2
  exit 1
fi

resolve_id() {
  local val="$1" rtype="$2"
  [ -z "$val" ] && { echo ""; return 0; }
  [[ "$val" == /subscriptions/* ]] && { echo "$val"; return 0; }
  local found
  found="$(az resource list --name "$val" --resource-type "$rtype" --query "[?name=='$val'].id | [0]" -o tsv | tr -d '\r')"
  if [ -z "$found" ]; then echo "[ERROR] $rtype '$val' not found in subscription '$CURRENT_SUB'." >&2; exit 1; fi
  echo "$found"
}

EXISTING_PLAN_ID="$(resolve_id "$EXISTING_PLAN_ID" "Microsoft.Web/serverfarms")"
EXISTING_MI_ID="$(resolve_id "$EXISTING_MI_ID" "Microsoft.ManagedIdentity/userAssignedIdentities")"
EXISTING_STORAGE_ID="$(resolve_id "$EXISTING_STORAGE_ID" "Microsoft.Storage/storageAccounts")"
EXISTING_KV_ID="$(resolve_id "$EXISTING_KV_ID" "Microsoft.KeyVault/vaults")"
EXISTING_LAW_ID="$(resolve_id "$EXISTING_LAW_ID" "Microsoft.OperationalInsights/workspaces")"

WEBAPP_ARM_ID="/subscriptions/$CURRENT_SUB/resourceGroups/$RESOURCE_GROUP/providers/Microsoft.Web/sites/$NAME"
RG_EXISTS="$(az group exists -n "$RESOURCE_GROUP" 2>/dev/null | tr -d '\r' || echo "false")"
EXISTING_SITE_JSON=""
[ "$RG_EXISTS" = "true" ] && EXISTING_SITE_JSON="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 -o json 2>/dev/null || echo "")"

if [ -n "$EXISTING_SITE_JSON" ]; then
  echo "==> Existing Web App '$NAME' detected; resuming idempotently."
  if [ -z "$EXISTING_PLAN_ID" ]; then
    EX_SITE_PLAN="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.serverFarmId -o tsv 2>/dev/null | tr -d '\r' || true)"
    [ -n "$EX_SITE_PLAN" ] && [ "$EX_SITE_PLAN" != "None" ] && [ "$EX_SITE_PLAN" != "null" ] && EXISTING_PLAN_ID="$EX_SITE_PLAN"
  fi
  if [ -z "$VNET_SUBNET_ID" ]; then
    EX_SITE_SBN="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.virtualNetworkSubnetId -o tsv 2>/dev/null | tr -d '\r' || true)"
    [ -n "$EX_SITE_SBN" ] && [ "$EX_SITE_SBN" != "None" ] && [ "$EX_SITE_SBN" != "null" ] && VNET_SUBNET_ID="$EX_SITE_SBN"
  fi
fi

ENABLE_ALWAYS_ON="true"
if [ -n "$EXISTING_PLAN_ID" ]; then
  PLAN_LOC="$(az resource show --ids "$EXISTING_PLAN_ID" --api-version 2023-12-01 --query location -o tsv | tr -d '\r ' | tr '[:upper:]' '[:lower:]')"
  PLAN_TIER="$(az resource show --ids "$EXISTING_PLAN_ID" --api-version 2023-12-01 --query sku.tier -o tsv 2>/dev/null | tr -d '\r' || true)"
  [ -z "$LOCATION" ] && LOCATION="$PLAN_LOC"
  { [ "$PLAN_TIER" = "Free" ] || [ "$PLAN_TIER" = "Shared" ]; } && ENABLE_ALWAYS_ON="false"
  if [ -z "$VNET_SUBNET_ID" ]; then
    PLAN_VNET_SBN="$(az rest --method get --url "https://management.azure.com${EXISTING_PLAN_ID}/virtualNetworkConnections?api-version=2023-12-01" --query "(value || @)[0].properties.vnetResourceId" -o tsv 2>/dev/null | tr -d '\r' || true)"
    [ -n "$PLAN_VNET_SBN" ] && [ "$PLAN_VNET_SBN" != "None" ] && VNET_SUBNET_ID="$PLAN_VNET_SBN"
  fi
fi
LOCATION="${LOCATION:-koreacentral}"

if [ "$RG_EXISTS" != "true" ]; then
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --tags "Application=$APP_SLUG" "HostingPlatform=app-service" -o none
fi

GENERATED_PASSWORD=0
if [ "$AUTH_PROVIDER" = "password" ] && [ "$USE_KV_SECRET" = "true" ] && [ -z "$ADMIN_PASSWORD" ]; then
  SECRET_EXISTS=0
  if [ "$ROTATE_PASSWORD" -eq 0 ] && [ -n "$EXISTING_KV_ID" ]; then
    if az rest --method get --url "https://management.azure.com${EXISTING_KV_ID}/secrets/${NAME}-admin-password?api-version=2023-07-01" -o none >/dev/null 2>&1; then
      SECRET_EXISTS=1
    fi
  fi
  if [ "$SECRET_EXISTS" -eq 0 ]; then
    ADMIN_PASSWORD="$(openssl rand -base64 24 2>/dev/null | tr -dc 'A-Za-z0-9' | head -c 24 || LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24)"
    GENERATED_PASSWORD=1
  fi
fi

MISSING_ST_GROUPS_JSON="[]"
CREATE_KV_PE="false"
DEPLOY_WEBAPP_PE="$ENABLE_WEBAPP_PE"
PRE_EXISTING_WEBAPP_PE_ID=""
SKIP_DIAG_SETTINGS="false"
SITES_DNS_ID=""; BLOB_DNS_ID=""; TABLE_DNS_ID=""; QUEUE_DNS_ID=""; VAULT_DNS_ID=""

ALL_PES_JSON="[]"
if [ -n "$EXISTING_STORAGE_ID" ] || [ -n "$EXISTING_KV_ID" ] || [ -n "$PE_SUBNET_ID" ]; then
  ALL_PES_JSON="$(az network private-endpoint list -o json 2>/dev/null || echo "[]")"
fi

if [ -n "$EXISTING_STORAGE_ID" ] && [ -n "$PE_SUBNET_ID" ] && [ "$CREATE_MISSING_SHARED_PES" = "true" ]; then
  MISSING_ST_GROUPS_JSON="$(printf '%s' "$ALL_PES_JSON" | "$PY_HELPER" -c '
import json, sys
target = sys.argv[1].lower()
pes = json.load(sys.stdin) or []
have = {str(g).lower() for pe in pes if pe.get("provisioningState") in (None, "Succeeded")
        for c in (pe.get("privateLinkServiceConnections") or []) + (pe.get("manualPrivateLinkServiceConnections") or [])
        if str(c.get("privateLinkServiceId") or "").lower() == target for g in (c.get("groupIds") or [])}
print(json.dumps([g for g in ("blob",) if g not in have]))
' "$EXISTING_STORAGE_ID")"
fi

if [ -n "$PE_SUBNET_ID" ]; then
  PRE_EXISTING_WEBAPP_PE_ID="$(printf '%s' "$ALL_PES_JSON" | "$PY_HELPER" -c '
import json, sys
target = sys.argv[1].lower()
for pe in (json.load(sys.stdin) or []):
    if pe.get("provisioningState") == "Succeeded":
        for c in (pe.get("privateLinkServiceConnections") or []) + (pe.get("manualPrivateLinkServiceConnections") or []):
            if str(c.get("privateLinkServiceId") or "").lower() == target and "sites" in [str(g).lower() for g in (c.get("groupIds") or [])]:
                print(str(pe.get("id") or ""))
                sys.exit(0)
print("")
' "$WEBAPP_ARM_ID")"
  [ -n "$PRE_EXISTING_WEBAPP_PE_ID" ] && DEPLOY_WEBAPP_PE="false"
fi

if [ -n "$EXISTING_SITE_JSON" ] && [ -n "$EXISTING_LAW_ID" ]; then
  OTHER_DIAG="$(az rest --method get --url "https://management.azure.com${WEBAPP_ARM_ID}/providers/Microsoft.Insights/diagnosticSettings?api-version=2021-05-01-preview" --query "length((value || @)[?to_lower(properties.workspaceId)=='${EXISTING_LAW_ID,,}' && to_lower(name)!='diag-${NAME,,}'])" -o tsv 2>/dev/null | tr -d '\r' || echo "0")"
  [ "${OTHER_DIAG:-0}" != "0" ] && SKIP_DIAG_SETTINGS="true"
fi

COMPILED_JSON="$HERE/azuredeploy.json"
BICEP_MAIN="$HERE/main.bicep"
TEMPLATE_FILE="$COMPILED_JSON"
[ ! -f "$TEMPLATE_FILE" ] && TEMPLATE_FILE="$BICEP_MAIN"

RG_TAGS_JSON="$(az group show -n "$RESOURCE_GROUP" --query tags -o json 2>/dev/null || echo "{}")"
PARAM_FILE="$(mktemp)"
TEMP_SCM_OPENED=0
cleanup_all() {
  rm -f "$PARAM_FILE"
  if [ "$TEMP_SCM_OPENED" -eq 1 ]; then
    echo "==> Restoring Web App & SCM network lockdown (publicNetworkAccess=$WEBAPP_PUBLIC_ACCESS)..."
    local restore_body
    restore_body="$(mktemp)"
    "$PY_HELPER" -c '
import json, sys
pna, loc, ips_raw = sys.argv[1], sys.argv[2], sys.argv[3]
rules = [{"name": f"allow-client-{i+1}", "ipAddress": ip if "/" in ip else f"{ip}/32", "action": "Allow", "priority": 100 + i*10}
         for i, ip in enumerate([x.strip() for x in ips_raw.split(",") if x.strip()])]
def_act = "Deny" if (pna == "Disabled" or rules) else "Allow"
json.dump({"location": loc, "properties": {"publicNetworkAccess": pna, "siteConfig": {
    "publicNetworkAccess": pna, "ipSecurityRestrictions": rules, "ipSecurityRestrictionsDefaultAction": def_act,
    "scmIpSecurityRestrictions": rules, "scmIpSecurityRestrictionsDefaultAction": def_act, "scmIpSecurityRestrictionsUseMain": False
}}}, open(sys.argv[4], "w", encoding="utf-8"))
' "$WEBAPP_PUBLIC_ACCESS" "$LOCATION" "$ALLOWED_IP_CIDRS" "$restore_body"
    az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$restore_body" -o none >/dev/null 2>&1 || true
    rm -f "$restore_body"
  fi
}
trap cleanup_all EXIT

DO_RBAC="false"
[ "$ASSIGN_RBAC" -eq 1 ] && [ "$SKIP_RBAC" -eq 0 ] && DO_RBAC="true"

"$PY_HELPER" - "$PARAM_FILE" "$RG_TAGS_JSON" "$EXTRA_TAGS_JSON" "$MISSING_ST_GROUPS_JSON" "$ALLOWED_IP_CIDRS" \
  "$LOCATION" "$NAME" "$PYTHON_VERSION" "$PLAN_SKU" "$ENABLE_ALWAYS_ON" \
  "$EXISTING_PLAN_ID" "$EXISTING_STORAGE_ID" "$EXISTING_KV_ID" "$EXISTING_LAW_ID" \
  "$STORAGE_NAMESPACE" "$WEBAPP_PUBLIC_ACCESS" "$([ "$ORYX_BUILD" -eq 1 ] && echo true || echo false)" \
  "$([ "$PUBLIC_STORAGE" -eq 1 ] && echo false || echo true)" "$AUTH_PROVIDER" "$USE_KV_SECRET" "$ADMIN_USERNAME" "$ADMIN_PASSWORD_HASH" "$ADMIN_PASSWORD" \
  "${ENTRA_TENANT_ID:-$TENANT_ID}" "$ENTRA_CLIENT_ID" "$OPERATOR_OBJECT_IDS" \
  "$TARGET_SUBSCRIPTION_IDS" "$FOUNDRY_ENDPOINT" "$FOUNDRY_AGENT_NAME" "$FOUNDRY_AGENT_VERSION" \
  "$SCHEDULE_CRON" "$ENABLE_MAIL" "$EMAIL_SENDER" "$EMAIL_RECIPIENT" "$MAIL_LOGIC_SECRET" \
  "$VNET_SUBNET_ID" "$VNET_ROUTE_ALL" "$PE_SUBNET_ID" "$PE_RESOURCE_GROUP" "$DEPLOY_WEBAPP_PE" "$CREATE_KV_PE" \
  "$SITES_DNS_ID" "$BLOB_DNS_ID" "$TABLE_DNS_ID" "$QUEUE_DNS_ID" "$VAULT_DNS_ID" \
  "$DO_RBAC" "$RESOURCE_SCOPED_RBAC" "$SKIP_DIAG_SETTINGS" "$APP_SLUG" "$MANAGED_IDENTITY_NAME" "$EXISTING_MI_ID" <<'PY'
import json, sys
a = sys.argv[1:]
rg_tags = json.loads(a[1] or "{}") or {}
extra_tags = json.loads(a[2] or "{}") or {}
missing_groups = json.loads(a[3] or "[]")
allowed_ips = [x.strip() for x in a[4].split(",") if x.strip()]
tags = {"Application": a[49], "HostingPlatform": "app-service"}
for k, v in rg_tags.items():
    if not str(k).startswith("hidden-"):
        tags[str(k)] = str(v)
for k, v in extra_tags.items():
    tags[str(k)] = str(v)
if ("Service" in tags or "ServiceGrade" in tags or "Name" in tags) and "Name" not in extra_tags:
    tags["Name"] = a[6]
b = lambda s: str(s).lower() == "true"
params = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {
        "location": {"value": a[5]},
        "webAppName": {"value": a[6]},
        "pythonVersion": {"value": a[7]},
        "appServicePlanSku": {"value": a[8]},
        "enableAlwaysOn": {"value": b(a[9])},
        "existingAppServicePlanId": {"value": a[10]},
        "managedIdentityName": {"value": a[50]},
        "existingManagedIdentityId": {"value": a[51]},
        "existingStorageAccountId": {"value": a[11]},
        "existingKeyVaultId": {"value": a[12]},
        "existingLogAnalyticsWorkspaceId": {"value": a[13]},
        "skipDiagnosticSettings": {"value": b(a[48])},
        "storageNamespaceOverride": {"value": a[14]},
        "webAppPublicNetworkAccess": {"value": a[15]},
        "allowedIpCidrs": {"value": allowed_ips},
        "useOryxBuild": {"value": b(a[16])},
        "enablePrivateNetworking": {"value": b(a[17])},
        "authProvider": {"value": a[18]},
        "useKeyVaultSecret": {"value": b(a[19])},
        "adminUsername": {"value": a[20]},
        "adminPasswordHash": {"value": a[21]},
        "adminPassword": {"value": a[22]},
        "entraTenantId": {"value": a[23]},
        "entraClientId": {"value": a[24]},
        "operatorObjectIds": {"value": a[25]},
        "targetSubscriptionIds": {"value": a[26]},
        "foundryEndpoint": {"value": a[27]},
        "foundryAgentName": {"value": a[28]},
        "foundryAgentVersion": {"value": a[29]},
        "scheduleCronExpression": {"value": a[30]},
        "enableMail": {"value": b(a[31])},
        "emailSenderAddress": {"value": a[32]},
        "emailRecipientAddress": {"value": a[33]},
        "mailLogicAppSecretName": {"value": a[34]},
        "vnetIntegrationSubnetId": {"value": a[35]},
        "vnetRouteAllEnabled": {"value": b(a[36])},
        "privateEndpointSubnetId": {"value": a[37]},
        "privateEndpointResourceGroup": {"value": a[38]},
        "enableWebAppPrivateEndpoint": {"value": b(a[39])},
        "storagePrivateEndpointGroups": {"value": missing_groups},
        "createKeyVaultPrivateEndpoint": {"value": b(a[40])},
        "sitesPrivateDnsZoneId": {"value": a[41]},
        "blobPrivateDnsZoneId": {"value": a[42]},
        "tablePrivateDnsZoneId": {"value": a[43]},
        "queuePrivateDnsZoneId": {"value": a[44]},
        "vaultPrivateDnsZoneId": {"value": a[45]},
        "assignDataPlaneRbac": {"value": b(a[46])},
        "resourceScopedDataPlaneRbac": {"value": b(a[47])},
        "tags": {"value": tags},
    },
}
json.dump(params, open(a[0], "w", encoding="utf-8"))
PY

echo "==> Validating infrastructure changes with ARM what-if..."
az deployment group what-if -g "$RESOURCE_GROUP" --name "${APP_SLUG}-appservice-preview" --template-file "$TEMPLATE_FILE" --parameters "@$PARAM_FILE"
[ "$WHAT_IF_ONLY" -eq 1 ] && exit 0

echo "==> Deploying App Service ARM template..."
DEPLOY_JSON="$(az deployment group create -g "$RESOURCE_GROUP" --name "${APP_SLUG}-appservice-$(date -u +%Y%m%d%H%M%S)" --template-file "$TEMPLATE_FILE" --parameters "@$PARAM_FILE" --query properties.outputs -o json)"
PRINCIPAL_ID="$(printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)["principalId"]["value"])')"
HOST_NAME="$(printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)["webAppHostName"]["value"])')"
WEBAPP_PE_ID="$(printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; o=json.load(sys.stdin); print(o.get("webAppPrivateEndpointId",{}).get("value","") or sys.argv[1])' "$PRE_EXISTING_WEBAPP_PE_ID")"

[ "$GENERATED_PASSWORD" -eq 1 ] && echo "==> Generated admin password (stored in Key Vault, shown once): $ADMIN_PASSWORD"

if [ -z "$PACKAGE_PATH" ]; then
  if [ -f "$HERE/${APP_SLUG}.zip" ]; then PACKAGE_PATH="$HERE/${APP_SLUG}.zip"
  elif [ -n "$ROOT" ]; then PACKAGE_PATH="$ROOT/artifacts/appservice/${APP_SLUG}.zip"; fi
fi
if [ -f "${PACKAGE_PATH}.sha256" ] && command -v sha256sum >/dev/null 2>&1; then
  EXP_SHA="$(awk '{print tolower($1)}' "${PACKAGE_PATH}.sha256")"
  ACT_SHA="$(sha256sum "$PACKAGE_PATH" | awk '{print tolower($1)}')"
  [ "$EXP_SHA" != "$ACT_SHA" ] && { echo "[ERROR] SHA-256 mismatch for $PACKAGE_PATH" >&2; exit 1; }
fi

WEBAPP_PE_IP=""
if [ -n "$WEBAPP_PE_ID" ]; then
  WEBAPP_PE_IP="$(az resource show --ids "$WEBAPP_PE_ID" --api-version 2024-05-01 --query "properties.customDnsConfigs[0].ipAddresses[0]" -o tsv 2>/dev/null | tr -d '\r' || true)"
  [ "$WEBAPP_PE_IP" = "None" ] && WEBAPP_PE_IP=""
fi

PRE_STATE="$(az webapp show -g "$RESOURCE_GROUP" -n "$NAME" --query state -o tsv 2>/dev/null | tr -d '\r' || true)"
[ "$PRE_STATE" = "Stopped" ] && { az webapp start -g "$RESOURCE_GROUP" -n "$NAME" -o none; sleep 5; }

DEPLOY_MODE="kudu_temp_scm_ip"
RESOLVE_ARGS=()
TOKEN="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
CODE_DIR="$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $TOKEN" "https://${NAME}.scm.azurewebsites.net/api/deployments" || echo "000")"
if [ "$CODE_DIR" = "200" ]; then
  DEPLOY_MODE="kudu_direct"
elif [ -n "$WEBAPP_PE_IP" ]; then
  CODE_RES="$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 4 --max-time 15 --resolve "${NAME}.scm.azurewebsites.net:443:${WEBAPP_PE_IP}" -H "Authorization: Bearer $TOKEN" "https://${NAME}.scm.azurewebsites.net/api/deployments" || echo "000")"
  if [ "$CODE_RES" = "200" ]; then
    DEPLOY_MODE="kudu_resolve"
    RESOLVE_ARGS=(--resolve "${NAME}.scm.azurewebsites.net:443:${WEBAPP_PE_IP}")
  fi
fi

if [ "$DEPLOY_MODE" = "kudu_temp_scm_ip" ]; then
  if [ "$ALLOW_IP_RULES" -eq 0 ]; then
    echo "[ERROR] Cannot reach Kudu Private Endpoint for '$NAME' from this network, and temporary SCM IP allowlisting is strictly forbidden outside sub-az01-og084902-stg-cloudwiz ($KT_STG_CLOUDWIZ_SUB_ID). Run from an internal VNet/Jumpbox." >&2
    exit 1
  fi
  CALLER_IP="$(curl -4 -fsS --connect-timeout 4 --max-time 8 https://api.ipify.org || curl -4 -fsS --connect-timeout 4 --max-time 8 https://ifconfig.me/ip)"
  echo "==> Temporarily allowing deployer IP (${CALLER_IP}/32) on Kudu SCM only (DefaultAction=Deny)..."
  OPEN_BODY="$(mktemp)"
  "$PY_HELPER" -c '
import json, sys
loc, ip, ips_raw = sys.argv[1], sys.argv[2], sys.argv[3]
rules = [{"name": f"allow-client-{i+1}", "ipAddress": x if "/" in x else f"{x}/32", "action": "Allow", "priority": 100 + i*10}
         for i, x in enumerate([s.strip() for s in ips_raw.split(",") if s.strip()])]
scm_rules = [{"name": "temp-deployer-scm", "ipAddress": f"{ip}/32", "action": "Allow", "priority": 90}] + rules
json.dump({"location": loc, "properties": {"publicNetworkAccess": "Enabled", "siteConfig": {
    "publicNetworkAccess": "Enabled", "ipSecurityRestrictions": rules, "ipSecurityRestrictionsDefaultAction": "Deny",
    "scmIpSecurityRestrictions": scm_rules, "scmIpSecurityRestrictionsDefaultAction": "Deny", "scmIpSecurityRestrictionsUseMain": False
}}}, open(sys.argv[4], "w", encoding="utf-8"))
' "$LOCATION" "$CALLER_IP" "$ALLOWED_IP_CIDRS" "$OPEN_BODY"
  az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$OPEN_BODY" -o none
  rm -f "$OPEN_BODY"
  TEMP_SCM_OPENED=1
  for _ in $(seq 1 15); do
    TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
    [ "$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $TOK" "https://${NAME}.scm.azurewebsites.net/api/deployments" || echo "000")" = "200" ] && break
    sleep 6
  done
fi

BEFORE_IDS="$(curl -4 -fsS "${RESOLVE_ARGS[@]}" -H "Authorization: Bearer $(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')" "https://${NAME}.scm.azurewebsites.net/api/deployments" 2>/dev/null | "$PY_HELPER" -c 'import json,sys; print(",".join(str(x.get("id","")) for x in (json.load(sys.stdin) or []) if x.get("id")))' || true)"

echo "==> Deploying ZIP directly to App Service Kudu ($DEPLOY_MODE — zero Storage Account access)..."
for attempt in $(seq 1 5); do
  TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
  HTTP_CODE="$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 15 --max-time 900 "${RESOLVE_ARGS[@]}" -X POST -H "Authorization: Bearer $TOK" -H "Content-Type: application/octet-stream" --data-binary "@$PACKAGE_PATH" "https://${NAME}.scm.azurewebsites.net/api/publish?type=zip&clean=true&restart=true&async=true" || echo "000")"
  [[ "$HTTP_CODE" =~ ^20[0-9]$ ]] && break
  [ "$attempt" -eq 5 ] && { echo "[ERROR] Kudu ZIP upload failed (HTTP $HTTP_CODE)." >&2; exit 1; }
  sleep 15
done

echo "==> Waiting for Kudu extraction to finish..."
for _ in $(seq 1 60); do
  sleep 8
  TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
  DEPS="$(curl -4 -fsS "${RESOLVE_ARGS[@]}" -H "Authorization: Bearer $TOK" "https://${NAME}.scm.azurewebsites.net/api/deployments" 2>/dev/null || echo "[]")"
  STATE="$(printf '%s' "$DEPS" | "$PY_HELPER" -c '
import json, sys
before = set(x for x in sys.argv[1].split(",") if x)
items = [x for x in (json.load(sys.stdin) or []) if x.get("id") and (not before or str(x["id"]) not in before)]
if items and items[0].get("complete"):
    print("ok" if items[0].get("status") == 4 else f"fail:{items[0].get(\"status_text\")}")
' "$BEFORE_IDS")"
  [ "$STATE" = "ok" ] && break
  [[ "$STATE" == fail:* ]] && { echo "[ERROR] Kudu extraction failed: $STATE" >&2; exit 1; }
done

az webapp restart -g "$RESOURCE_GROUP" -n "$NAME" -o none
echo "Deployment succeeded: https://$HOST_NAME (Managed ID: $PRINCIPAL_ID)"
