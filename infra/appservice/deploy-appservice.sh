#!/usr/bin/env bash
# KT Landing Zone & Shared MSP Infrastructure — Contributor-only, zero-Storage-write, idempotent/resumable
# Azure App Service (Linux) deployment script (Bash) for AzBrief Enterprise.
set -euo pipefail

APP_SLUG="azbrief"
# The bash 3.2 of macOS has no lowercase expansion and rejects empty arrays under 'set -u'.
lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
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
WHAT_IF_ONLY=0
NO_WAIT_HEALTH=0
TARGET_SUBSCRIPTION_IDS=""
FOUNDRY_ENDPOINT=""
FOUNDRY_MODEL_DEPLOYMENT="gpt-6-luna"
SCHEDULE_CRON="0 2 * * *"
ENABLE_MAIL="false"
EMAIL_SENDER=""
EMAIL_RECIPIENT=""
MAIL_LOGIC_SECRET=""
VNET_SUBNET_ID=""
VNET_SUBNET_NAME=""
VNET_SUBNET_PREFIX=""
VNET_ROUTE_ALL="true"
PE_SUBNET_ID=""
PE_RESOURCE_GROUP=""
ENABLE_WEBAPP_PE="true"
CREATE_MISSING_SHARED_PES="true"
PYTHON_VERSION="3.12"
AUTH_PROVIDER="password"
USE_KV_SECRET="false"
ADMIN_USERNAME="admin"
INITIAL_PASSWORD_HASH="pbkdf2_sha256:600000:0505ade079a8a3dabbe87ed5811e57b0:d722e986d4b1494fe3a52cac14a785a4d705238437d31cb462eb8f357b57e475"  # admin / password
ADMIN_PASSWORD_HASH="$INITIAL_PASSWORD_HASH"
ADMIN_PASSWORD=""
ROTATE_PASSWORD=0
ENTRA_TENANT_ID=""
ENTRA_CLIENT_ID=""
OPERATOR_OBJECT_IDS=""
ORYX_BUILD=0
PUBLIC_STORAGE=0
PACKAGE_PATH=""
SKIP_BUILD=0
ASSIGN_RBAC=0
SKIP_RBAC=0
ALLOW_LAB_SIMULATION=0
CLI_PNA_SET=0
EXTRA_TAGS_JSON="{}"
APP_SETTINGS_JSON="{}"

parse_options() {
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
      --webapp-public-access) WEBAPP_PUBLIC_ACCESS="$2"; CLI_PNA_SET=1; shift 2 ;;
      --allowed-ips|--allowed-ip-cidrs) ALLOWED_IP_CIDRS="$2"; shift 2 ;;
      --what-if) WHAT_IF_ONLY=1; shift ;;
      --target-subscriptions) TARGET_SUBSCRIPTION_IDS="$2"; shift 2 ;;
      --foundry-endpoint) FOUNDRY_ENDPOINT="$2"; shift 2 ;;
      --foundry-model-deployment) FOUNDRY_MODEL_DEPLOYMENT="$2"; shift 2 ;;
      --schedule-cron) SCHEDULE_CRON="$2"; shift 2 ;;
      --enable-mail) ENABLE_MAIL="true"; shift ;;
      --email-sender) EMAIL_SENDER="$2"; shift 2 ;;
      --email-recipient) EMAIL_RECIPIENT="$2"; shift 2 ;;
      --mail-logicapp-secret-name) MAIL_LOGIC_SECRET="$2"; shift 2 ;;
      --vnet-subnet-id) VNET_SUBNET_ID="$2"; shift 2 ;;
      --vnet-subnet-name) VNET_SUBNET_NAME="$2"; shift 2 ;;
      --vnet-subnet-prefix) VNET_SUBNET_PREFIX="$2"; shift 2 ;;
      --vnet-route-all) VNET_ROUTE_ALL="true"; shift ;;
      --no-vnet-route-all) VNET_ROUTE_ALL="false"; shift ;;
      --no-wait-health) NO_WAIT_HEALTH=1; shift ;;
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
      --skip-build) SKIP_BUILD=1; shift ;;
      --assign-rbac) ASSIGN_RBAC=1; shift ;;
      --skip-rbac) SKIP_RBAC=1; shift ;;
      --allow-lab-simulation) ALLOW_LAB_SIMULATION=1; shift ;;
      *) echo "Unknown argument: $1" >&2; exit 2 ;;
    esac
  done
}
parse_options "$@"

if [ -z "$CONFIG_FILE" ]; then
  if [ -f "$HERE/deploy.config.json" ]; then
    CONFIG_FILE="$HERE/deploy.config.json"
  elif [ -f "$HERE/deploy.config.example.json" ] && { [ -z "$NAME" ] || [ -z "$RESOURCE_GROUP" ]; }; then
    CONFIG_FILE="$HERE/deploy.config.example.json"
    echo "==> deploy.config.json not found; loading pre-filled defaults from deploy.config.example.json"
  fi
fi

if [ -n "$CONFIG_FILE" ]; then
  if [ ! -f "$CONFIG_FILE" ]; then echo "[ERROR] Config file not found: $CONFIG_FILE" >&2; exit 2; fi
  echo "==> Loading configuration from '$CONFIG_FILE'..."
  eval "$("$PY_HELPER" - "$CONFIG_FILE" <<'PY'
import json, re, shlex, sys
raw_lines = [ln for ln in open(sys.argv[1], encoding="utf-8").read().splitlines() if not re.match(r"^\s*//", ln)]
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
    "SUBSCRIPTION_ID": s("subscriptionId"),
    "RESOURCE_GROUP": s("resourceGroup"),
    "LOCATION": s("location"),
    "NAME": s("webAppName", "name"),
    "WEBAPP_PUBLIC_ACCESS": s("webAppPublicNetworkAccess"),
    "ALLOWED_IP_CIDRS": s("allowedIpCidrs"),
    "PYTHON_VERSION": s("pythonVersion"),
    "PLAN_SKU": s("appServicePlanSku"),
    "EXISTING_PLAN_ID": s("appServicePlan", "appServicePlanId"),
    "MANAGED_IDENTITY_NAME": s("managedIdentityName"),
    "EXISTING_MI_ID": s("existingManagedIdentityId", "existingManagedIdentity"),
    "EXISTING_STORAGE_ID": s("storageAccount", "storageAccountName"),
    "EXISTING_KV_ID": s("keyVault", "keyVaultName"),
    "EXISTING_LAW_ID": s("logAnalyticsWorkspace", "logAnalyticsWorkspaceId"),
    "STORAGE_NAMESPACE": s("storageNamespace"),
    "VNET_SUBNET_ID": s("vnetIntegrationSubnetId"),
    "VNET_SUBNET_NAME": s("vnetIntegrationSubnetName"),
    "VNET_SUBNET_PREFIX": s("vnetIntegrationSubnetPrefix"),
    "VNET_ROUTE_ALL": s("vnetRouteAllEnabled"),
    "PE_SUBNET_ID": s("privateEndpointSubnetId"),
    "PE_RESOURCE_GROUP": s("privateEndpointResourceGroup"),
    "ENABLE_WEBAPP_PE": s("enableWebAppPrivateEndpoint"),
    "CREATE_MISSING_SHARED_PES": s("createMissingSharedPrivateEndpoints"),
    "TARGET_SUBSCRIPTION_IDS": s("targetSubscriptionIds"),
    "FOUNDRY_ENDPOINT": s("foundryEndpoint"),
    "FOUNDRY_MODEL_DEPLOYMENT": s("foundryModelDeployment"),
    "SCHEDULE_CRON": s("scheduleCronExpression"),
    "ENABLE_MAIL": s("enableMail"),
    "EMAIL_SENDER": s("emailSenderAddress"),
    "EMAIL_RECIPIENT": s("emailRecipientAddress"),
    "MAIL_LOGIC_SECRET": s("mailLogicAppSecretName"),
    "AUTH_PROVIDER": s("authProvider"),
    "USE_KV_SECRET": s("useKeyVaultSecret"),
    "ADMIN_USERNAME": s("adminUsername"),
    "ADMIN_PASSWORD_HASH": s("adminPasswordHash"),
    "ENTRA_TENANT_ID": s("entraTenantId"),
    "ENTRA_CLIENT_ID": s("entraClientId"),
    "OPERATOR_OBJECT_IDS": s("operatorObjectIds"),
    "ASSIGN_RBAC": "1" if cfg.get("assignRoleAssignments") else "",
    "SKIP_RBAC": "1" if cfg.get("skipRoleAssignments") else "",
    "PACKAGE_PATH": s("packagePath"),
    "APP_SETTINGS_JSON": json.dumps(cfg.get("appSettings") or {}),
    "EXTRA_TAGS_JSON": json.dumps({k: v for k, v in (cfg.get("tags") or {}).items() if not str(k).startswith("_")}),
}
for k, v in pairs.items():
    if v:
        print(f"{k}={shlex.quote(v)}")
PY
)"
  parse_options "$@"  # an option wins over the file
fi

if [ -t 0 ] && [ -z "${CI:-}" ] && [ -z "${GITHUB_ACTIONS:-}" ]; then
  [ -z "$RESOURCE_GROUP" ] && read -r -p "Enter target per-app Resource Group name (resourceGroup): " RESOURCE_GROUP
  [ -z "$NAME" ] && read -r -p "Enter target Linux App Service name (webAppName): " NAME
  if [ "$AUTH_PROVIDER" = "entra" ] && [ -z "$ENTRA_CLIENT_ID" ]; then
    read -r -p "Enter Entra App Registration Client ID (entraClientId): " ENTRA_CLIENT_ID
  fi
  if [ "$ENABLE_MAIL" = "true" ] && [ -z "$MAIL_LOGIC_SECRET" ] && [ -z "$EMAIL_SENDER" ] && [ "$WHAT_IF_ONLY" -eq 0 ]; then
    read -r -p "Enter KT M365 E5 sender email address for Microsoft Graph sendMail (emailSenderAddress, or press Enter to configure later): " EMAIL_SENDER
  fi
fi

if [ -z "$NAME" ] || [ -z "$RESOURCE_GROUP" ]; then
  echo "Required: --name <webapp> --resource-group <rg> (or provide ./deploy.config.json)" >&2
  exit 2
fi
if [ "$AUTH_PROVIDER" = "entra" ] && [ -z "$ENTRA_CLIENT_ID" ]; then
  echo "[ERROR] entraClientId (--entra-client-id) is required when authProvider is entra." >&2
  exit 2
fi

if [ -n "$VNET_SUBNET_ID" ] && [[ "$VNET_SUBNET_ID" != /* ]]; then
  [ -z "$VNET_SUBNET_NAME" ] && VNET_SUBNET_NAME="$VNET_SUBNET_ID"
  VNET_SUBNET_ID=""
fi
HAS_EXPLICIT_VNET_SUBNET="false"
if [ -n "$VNET_SUBNET_ID" ] || [ -n "$VNET_SUBNET_NAME" ]; then
  HAS_EXPLICIT_VNET_SUBNET="true"
fi

[ -n "$SUBSCRIPTION_ID" ] && az account set --subscription "$SUBSCRIPTION_ID"
CURRENT_SUB="$(az account show --query id -o tsv | tr -d '\r')"
TENANT_ID="$(az account show --query tenantId -o tsv | tr -d '\r')"
KT_TENANT_ID="e6c9ec09-8430-4a99-bf15-242bc089b409"
KT_STG_CLOUDWIZ_SUB_ID="85917d52-02ad-493b-a2f7-d6180b0750aa"
KT_REQUIRED_IP_CIDRS="211.47.20.25/32,211.47.20.26/32"
IS_KT_STG_CLOUDWIZ="false"
[ "$(lower "$CURRENT_SUB")" = "$KT_STG_CLOUDWIZ_SUB_ID" ] && IS_KT_STG_CLOUDWIZ="true"
ALLOW_IP_RULES=0
if [ "$IS_KT_STG_CLOUDWIZ" = "true" ] || [ "$(lower "$TENANT_ID")" != "$KT_TENANT_ID" ] || [ "$ALLOW_LAB_SIMULATION" -eq 1 ]; then
  ALLOW_IP_RULES=1
fi

if [[ "$(lower "$RESOURCE_GROUP")" =~ -(common|network|ai)-[0-9]+$ ]]; then
  echo "[ERROR] Dedicated app resources must be placed in a dedicated per-app Resource Group (got shared RG '$RESOURCE_GROUP')." >&2
  exit 1
fi
if [[ "$(lower "$EXISTING_STORAGE_ID")" =~ (^|/)staz01stgcloudwizmsprt01$ ]]; then
  echo "[ERROR] Storage Account 'staz01stgcloudwizmsprt01' is reserved exclusively for Logic App Standard runtime. Use 'staz01stgcloudwizmsp01' instead." >&2
  exit 1
fi
if [[ "$(lower "$EXISTING_PLAN_ID")" =~ (^|/)asp-az01-stg-cloudwiz-msp-logic-01$ ]]; then
  echo "[ERROR] App Service Plan 'asp-az01-stg-cloudwiz-msp-logic-01' is reserved for Logic App Standard workflows. Use 'asp-az01-stg-cloudwiz-msp-web-01' instead." >&2
  exit 1
fi
if [[ "$(lower "$EXISTING_KV_ID")" =~ (^|/)kv-az01-stg-cloudwiz-msp$ ]] || [[ "$(lower "$EXISTING_KV_ID")" =~ /resourcegroups/[^/]*-(common|network|ai)-[0-9]+/providers/microsoft\.keyvault/vaults/ ]]; then
  echo "[ERROR] Shared hosting Key Vault ('kv-az01-stg-cloudwiz-msp') must NOT be used. Leave 'keyVault' empty ('') so a dedicated Key Vault is auto-provisioned in '$RESOURCE_GROUP' when needed, or specify a dedicated Key Vault in '$RESOURCE_GROUP'." >&2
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
EXISTING_LAW_ID="$(resolve_id "$EXISTING_LAW_ID" "Microsoft.OperationalInsights/workspaces")"

RG_EXISTS="$(az group exists -n "$RESOURCE_GROUP" 2>/dev/null | tr -d '\r' || echo "false")"
DEDICATED_KV_NAME=""
if [ -n "$EXISTING_KV_ID" ]; then
  if [[ "$EXISTING_KV_ID" != /subscriptions/* ]]; then
    FOUND_KV_ID="$(az resource list --name "$EXISTING_KV_ID" --resource-type "Microsoft.KeyVault/vaults" --query "[?name=='$EXISTING_KV_ID'].id | [0]" -o tsv | tr -d '\r' || true)"
    if [ -n "$FOUND_KV_ID" ] && [ "$FOUND_KV_ID" != "None" ]; then
      if [[ "$(lower "$FOUND_KV_ID")" =~ /resourcegroups/[^/]*-(common|network|ai)-[0-9]+/ ]]; then
        echo "[ERROR] Key Vault '$EXISTING_KV_ID' belongs to a shared RG. Use a dedicated Key Vault in '$RESOURCE_GROUP' instead." >&2
        exit 1
      fi
      EXISTING_KV_ID="$FOUND_KV_ID"
    else
      DEDICATED_KV_NAME="$EXISTING_KV_ID"
      EXISTING_KV_ID=""
    fi
  fi
elif [ "$RG_EXISTS" = "true" ]; then
  RG_KV_ID="$(az resource list -g "$RESOURCE_GROUP" --resource-type "Microsoft.KeyVault/vaults" --query "[].id" -o tsv 2>/dev/null | tr -d '\r' || true)"
  if [ "$(printf '%s' "$RG_KV_ID" | grep -c .)" -eq 1 ]; then
    EXISTING_KV_ID="$RG_KV_ID"
    echo "    Reusing existing dedicated Key Vault in '$RESOURCE_GROUP': ${RG_KV_ID##*/}"
  fi
fi

WEBAPP_ARM_ID="/subscriptions/$CURRENT_SUB/resourceGroups/$RESOURCE_GROUP/providers/Microsoft.Web/sites/$NAME"
EXISTING_SITE_JSON=""
[ "$RG_EXISTS" = "true" ] && EXISTING_SITE_JSON="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 -o json 2>/dev/null || echo "")"

EXISTING_MAIN_VNET_RULES_JSON="[]"
EXISTING_SCM_VNET_RULES_JSON="[]"
if [ -n "$EXISTING_SITE_JSON" ]; then
  echo "==> Existing Web App '$NAME' detected; resuming idempotently."
  if [ -z "$EXISTING_PLAN_ID" ]; then
    EX_SITE_PLAN="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.serverFarmId -o tsv 2>/dev/null | tr -d '\r' || true)"
    [ -n "$EX_SITE_PLAN" ] && [ "$EX_SITE_PLAN" != "None" ] && [ "$EX_SITE_PLAN" != "null" ] && EXISTING_PLAN_ID="$EX_SITE_PLAN"
  fi
  if [ "$HAS_EXPLICIT_VNET_SUBNET" != "true" ] && [ -z "$VNET_SUBNET_ID" ]; then
    EX_SITE_SBN="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.virtualNetworkSubnetId -o tsv 2>/dev/null | tr -d '\r' || true)"
    [ -n "$EX_SITE_SBN" ] && [ "$EX_SITE_SBN" != "None" ] && [ "$EX_SITE_SBN" != "null" ] && VNET_SUBNET_ID="$EX_SITE_SBN"
  fi
  EX_WEB_CFG_JSON="$(az rest --method get --url "https://management.azure.com${WEBAPP_ARM_ID}/config/web?api-version=2023-12-01" -o json 2>/dev/null || echo "{}")"
  eval "$(printf '%s' "$EX_WEB_CFG_JSON" | "$PY_HELPER" -c '
import json, shlex, sys
props = (json.load(sys.stdin) or {}).get("properties") or {}
ips = []
for key in ("ipSecurityRestrictions", "scmIpSecurityRestrictions"):
    for r in (props.get(key) or []):
        ip = str(r.get("ipAddress") or "").strip()
        if r.get("action") == "Allow" and ip and ip not in ("Any", "0.0.0.0/0", "::/0") and ":" not in ip and not str(r.get("name")).startswith("temp-deployer-scm"):
            ips.append(ip)
def vnet_rules(key, dname):
    return [{"name": str(r.get("name") or dname), "vnetSubnetResourceId": str(r["vnetSubnetResourceId"]), "action": "Allow", "priority": int(r.get("priority") or 300)}
            for r in (props.get(key) or []) if r.get("action") == "Allow" and r.get("vnetSubnetResourceId")]
joined_ips = ",".join(ips)
main_vnet_json = json.dumps(vnet_rules("ipSecurityRestrictions", "allow-vnet"))
scm_vnet_json = json.dumps(vnet_rules("scmIpSecurityRestrictions", "allow-vnet-scm"))
print(f"PRESERVED_SITE_IPS={shlex.quote(joined_ips)}")
print(f"EXISTING_MAIN_VNET_RULES_JSON={shlex.quote(main_vnet_json)}")
print(f"EXISTING_SCM_VNET_RULES_JSON={shlex.quote(scm_vnet_json)}")
')"
  [ -n "${PRESERVED_SITE_IPS:-}" ] && ALLOWED_IP_CIDRS="${ALLOWED_IP_CIDRS:+$ALLOWED_IP_CIDRS,}$PRESERVED_SITE_IPS"
fi

if [ "$IS_KT_STG_CLOUDWIZ" = "true" ]; then
  if ! { [ "$CLI_PNA_SET" -eq 1 ] && [ "$WEBAPP_PUBLIC_ACCESS" = "Disabled" ]; }; then
    WEBAPP_PUBLIC_ACCESS="Enabled"
  fi
  ALLOWED_IP_CIDRS="${KT_REQUIRED_IP_CIDRS}${ALLOWED_IP_CIDRS:+,$ALLOWED_IP_CIDRS}"
fi

if [ -n "$ALLOWED_IP_CIDRS" ]; then
  ALLOWED_IP_CIDRS="$("$PY_HELPER" -c '
import sys
seen, out = set(), []
for raw in sys.argv[1].split(","):
    c = raw.strip()
    if not c: continue
    c = c if "/" in c else f"{c}/32"
    if c.lower() not in seen:
        seen.add(c.lower()); out.append(c)
print(",".join(out))
' "$ALLOWED_IP_CIDRS")"
  [ -n "$ALLOWED_IP_CIDRS" ] && [ "$CLI_PNA_SET" -eq 0 ] && [ "$WEBAPP_PUBLIC_ACCESS" = "Disabled" ] && WEBAPP_PUBLIC_ACCESS="Enabled"
fi

ENABLE_ALWAYS_ON="true"
if [ -n "$EXISTING_PLAN_ID" ]; then
  PLAN_LOC="$(az resource show --ids "$EXISTING_PLAN_ID" --api-version 2023-12-01 --query location -o tsv | tr -d '\r ' | tr '[:upper:]' '[:lower:]')"
  PLAN_TIER="$(az resource show --ids "$EXISTING_PLAN_ID" --api-version 2023-12-01 --query sku.tier -o tsv 2>/dev/null | tr -d '\r' || true)"
  [ -z "$LOCATION" ] && LOCATION="$PLAN_LOC"
  { [ "$PLAN_TIER" = "Free" ] || [ "$PLAN_TIER" = "Shared" ]; } && ENABLE_ALWAYS_ON="false"
  if [ "$HAS_EXPLICIT_VNET_SUBNET" != "true" ] && [ -z "$VNET_SUBNET_ID" ]; then
    PLAN_VNET_SBN="$(az rest --method get --url "https://management.azure.com${EXISTING_PLAN_ID}/virtualNetworkConnections?api-version=2023-12-01" --query "(value || @)[0].properties.vnetResourceId" -o tsv 2>/dev/null | tr -d '\r' || true)"
    [ -n "$PLAN_VNET_SBN" ] && [ "$PLAN_VNET_SBN" != "None" ] && VNET_SUBNET_ID="$PLAN_VNET_SBN"
  fi
fi
LOCATION="${LOCATION:-koreacentral}"

DEFAULT_KT_VNET_ID="/subscriptions/${KT_STG_CLOUDWIZ_SUB_ID}/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-network-01/providers/Microsoft.Network/virtualNetworks/vnet-az01-og084902-cloudwiz-msp-01"
DEFAULT_KT_PE_SBN_ID="${DEFAULT_KT_VNET_ID}/subnets/sbn-az01-og084902-cloudwiz-msp-pe"
if [ "$IS_KT_STG_CLOUDWIZ" = "true" ] && [ -z "$PE_SUBNET_ID" ] && { [ "$ENABLE_WEBAPP_PE" = "true" ] || [ "$CREATE_MISSING_SHARED_PES" = "true" ]; }; then
  PE_SUBNET_ID="$DEFAULT_KT_PE_SBN_ID"
fi

if [ "$IS_KT_STG_CLOUDWIZ" = "true" ] && [ "$(lower "$VNET_ROUTE_ALL")" != "true" ]; then
  echo "[WARN] vnetRouteAllEnabled=false is ignored: in the KT environment all internet egress must flow through the VNet. External domains must be allowed on the Hub Firewall." >&2
  VNET_ROUTE_ALL="true"
fi

NEEDS_VNET_INT="false"
if [ "$IS_KT_STG_CLOUDWIZ" = "true" ] || [ -n "$VNET_SUBNET_ID" ] || [ -n "$VNET_SUBNET_NAME" ] || [ -n "$EXISTING_STORAGE_ID" ] || [ -n "$EXISTING_KV_ID" ] || [ -n "$DEDICATED_KV_NAME" ] || [ "$USE_KV_SECRET" = "true" ] || [ "$ENABLE_MAIL" = "true" ] || [ -n "$FOUNDRY_ENDPOINT" ]; then
  NEEDS_VNET_INT="true"
fi

if [ -z "$VNET_SUBNET_ID" ] && [ "$NEEDS_VNET_INT" = "true" ]; then
  TARGET_INT_VNET_ID="${PE_SUBNET_ID%%/subnets/*}"
  [ -z "$TARGET_INT_VNET_ID" ] && [ "$IS_KT_STG_CLOUDWIZ" = "true" ] && TARGET_INT_VNET_ID="$DEFAULT_KT_VNET_ID"
  if [ -n "$TARGET_INT_VNET_ID" ]; then
    VNET_SHOW_JSON="$(az network vnet show --ids "$TARGET_INT_VNET_ID" -o json 2>/dev/null || echo "")"
    if [ -n "$VNET_SHOW_JSON" ]; then
      eval "$(printf '%s' "$VNET_SHOW_JSON" | "$PY_HELPER" -c '
import ipaddress, json, re, shlex, sys
vnet = json.load(sys.stdin) or {}
req_name, req_pfx = sys.argv[1].strip(), sys.argv[2].strip()
subs = vnet.get("subnets") or []
delegated = [s for s in subs if any(d.get("serviceName") == "Microsoft.Web/serverFarms" for d in (s.get("delegations") or []))]
unused = sorted(
    [s for s in delegated if not (s.get("serviceAssociationLinks") or []) and not (s.get("ipConfigurations") or []) and not (s.get("privateEndpoints") or [])],
    key=lambda x: str(x.get("name") or ""),
)
pref_unused = [s for s in unused if "logic" not in str(s.get("name") or "").lower()]
sibling = next((s for s in delegated if "logic" not in str(s.get("name") or "").lower()), delegated[0] if delegated else {})
rt_id = str(((sibling or {}).get("routeTable") or {}).get("id") or "")
nsg_id = str(((sibling or {}).get("networkSecurityGroup") or {}).get("id") or "")

def free_27():
    used = []
    for s in subs:
        for p in ([s.get("addressPrefix")] if s.get("addressPrefix") else []) + (s.get("addressPrefixes") or []):
            try: used.append(ipaddress.ip_network(str(p), strict=False))
            except ValueError: pass
    for sp in ((vnet.get("addressSpace") or {}).get("addressPrefixes") or []):
        try:
            sp_net = ipaddress.ip_network(str(sp), strict=False)
            if sp_net.version != 4 or sp_net.prefixlen > 27: continue
            for cand in sp_net.subnets(new_prefix=27):
                if not any(cand.overlaps(u) for u in used):
                    return str(cand)
        except ValueError:
            pass
    return ""

def next_name():
    existing = {str(s.get("name") or "") for s in subs}
    stem, max_idx = "sbn-az01-og084902-cloudwiz-msp-app", 0
    for s in delegated:
        nm = str(s.get("name") or "")
        m = re.match(r"^(.*)-(\d{2})$", nm)
        if "logic" not in nm.lower() and m:
            stem, max_idx = m.group(1), max(max_idx, int(m.group(2)))
    vname = str(vnet.get("name") or "")
    if "cloudwiz-msp" not in vname and stem == "sbn-az01-og084902-cloudwiz-msp-app":
        vpfx = vname[5:] if vname.startswith("vnet-") else vname
        stem = f"sbn-{vpfx}-app"
    for idx in range(max(1, max_idx + 1), 100):
        cand = f"{stem}-{idx:02d}"
        if cand not in existing: return cand
    return f"{stem}-99"

pick_id, create_name, create_cidr = "", "", ""
if req_name:
    ex = next((s for s in subs if str(s.get("name") or "").lower() == req_name.lower()), None)
    if ex: pick_id = str(ex.get("id") or "")
    else: create_name, create_cidr = req_name, (req_pfx or free_27())
elif pref_unused:
    pick_id = str(pref_unused[0].get("id") or "")
elif unused:
    pick_id = str(unused[0].get("id") or "")
else:
    create_name, create_cidr = next_name(), free_27()

print(f"PICK_SBN_ID={shlex.quote(pick_id)}")
print(f"CREATE_SBN_NAME={shlex.quote(create_name)}")
print(f"CREATE_SBN_CIDR={shlex.quote(create_cidr)}")
print(f"SIBLING_RT_ID={shlex.quote(rt_id)}")
print(f"SIBLING_NSG_ID={shlex.quote(nsg_id)}")
' "$VNET_SUBNET_NAME" "$VNET_SUBNET_PREFIX")"
      if [ -n "${PICK_SBN_ID:-}" ]; then
        VNET_SUBNET_ID="$PICK_SBN_ID"
        echo "==> Selected unused VNet Integration subnet: $VNET_SUBNET_ID"
      elif [ -n "${CREATE_SBN_NAME:-}" ]; then
        if [ -z "${CREATE_SBN_CIDR:-}" ]; then
          echo "[ERROR] All existing VNet Integration subnets in '$TARGET_INT_VNET_ID' are in use and no free /27 CIDR remains." >&2
          exit 1
        fi
        INT_VNET_RG="$(printf '%s' "$TARGET_INT_VNET_ID" | cut -d'/' -f5)"
        INT_VNET_NAME="$(printf '%s' "$TARGET_INT_VNET_ID" | cut -d'/' -f9)"
        if [ "$WHAT_IF_ONLY" -eq 1 ]; then
          echo "==> [What-If] No unused VNet Integration subnet in '$INT_VNET_NAME'; '$CREATE_SBN_NAME' ($CREATE_SBN_CIDR) will be created on deployment."
        else
          SBN_ARGS=(network vnet subnet create -g "$INT_VNET_RG" --vnet-name "$INT_VNET_NAME" -n "$CREATE_SBN_NAME" --address-prefixes "$CREATE_SBN_CIDR" --delegations "Microsoft.Web/serverFarms")
          [ -n "${SIBLING_RT_ID:-}" ] && SBN_ARGS+=(--route-table "$SIBLING_RT_ID")
          [ -n "${SIBLING_NSG_ID:-}" ] && SBN_ARGS+=(--network-security-group "$SIBLING_NSG_ID")
          echo "==> Creating /27 VNet Integration subnet '$CREATE_SBN_NAME' ($CREATE_SBN_CIDR) in '$INT_VNET_NAME'..."
          VNET_SUBNET_ID="$(az "${SBN_ARGS[@]}" --query id -o tsv | tr -d '\r')"
        fi
      fi
    fi
  fi
fi

if [ "$IS_KT_STG_CLOUDWIZ" = "true" ] && [ -z "$VNET_SUBNET_ID" ] && { [ "$WHAT_IF_ONLY" -eq 0 ] || [ -z "${CREATE_SBN_NAME:-}" ]; }; then
  echo "[ERROR] No VNet Integration subnet was found, and KT apps must send all egress through the VNet. Check read access to '$DEFAULT_KT_VNET_ID' or set vnetIntegrationSubnetId." >&2
  exit 1
fi

if [ -n "$VNET_SUBNET_ID" ]; then
  SUBNET_STATE="$(az network vnet subnet show --ids "$VNET_SUBNET_ID" -o json | "$PY_HELPER" -c '
import json, sys
subnet = json.load(sys.stdin)
prefix = str(subnet.get("addressPrefix") or (subnet.get("addressPrefixes") or ["/28"])[0])
delegations = [str(d.get("serviceName")).lower() for d in subnet.get("delegations") or []]
if int(prefix.rsplit("/", 1)[-1]) > 28:
    print("small")
elif "microsoft.web/serverfarms" in delegations:
    print("ready")
elif delegations or subnet.get("ipConfigurations") or subnet.get("privateEndpoints"):
    print("used")
else:
    print("open")
' | tr -d '\r')"
  case "$SUBNET_STATE" in
    small) echo "[ERROR] VNet integration subnet '${VNET_SUBNET_ID##*/}' is smaller than /28." >&2; exit 1 ;;
    used) echo "[ERROR] Subnet '${VNET_SUBNET_ID##*/}' cannot be delegated to Microsoft.Web/serverFarms because it already contains resources or another delegation." >&2; exit 1 ;;
    open)
      if [ "$WHAT_IF_ONLY" -eq 1 ]; then
        echo "==> [What-If] Subnet '${VNET_SUBNET_ID##*/}' will be delegated to Microsoft.Web/serverFarms on deployment."
      else
        az network vnet subnet update --ids "$VNET_SUBNET_ID" --delegations "Microsoft.Web/serverFarms" -o none
      fi ;;
  esac
fi

if [ "$RG_EXISTS" != "true" ]; then
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --tags "Application=$APP_SLUG" "HostingPlatform=app-service" -o none
fi

GENERATED_PASSWORD=0
if [ "$AUTH_PROVIDER" = "password" ]; then
  if [ "$USE_KV_SECRET" = "true" ]; then
    if [ -z "$ADMIN_PASSWORD" ] && [ "$ROTATE_PASSWORD" -eq 1 ]; then
      ADMIN_PASSWORD="$(openssl rand -base64 24 2>/dev/null | tr -dc 'A-Za-z0-9' | head -c 24 || LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 24)"
      GENERATED_PASSWORD=1
    elif [ -z "$ADMIN_PASSWORD" ]; then
      VAULT_SECRETS=""
      if [ -n "$EXISTING_KV_ID" ]; then
        VAULT_SECRETS="$(az rest --method get --url "https://management.azure.com${EXISTING_KV_ID}/secrets?api-version=2023-07-01" --query "value[].name" -o tsv | tr -d '\r')"
      fi
      grep -qixF -- "${NAME}-admin-password" <<<"$VAULT_SECRETS" || ADMIN_PASSWORD="password"
    fi
  elif [ -n "$ADMIN_PASSWORD" ]; then
    ADMIN_PASSWORD_HASH="$("$PY_HELPER" -c 'import hashlib,os,sys; s=os.urandom(16); dk=hashlib.pbkdf2_hmac("sha256",sys.argv[1].encode(),s,600000); print(f"pbkdf2_sha256:600000:{s.hex()}:{dk.hex()}")' "$ADMIN_PASSWORD")"
    ADMIN_PASSWORD=""
  elif [ "$ADMIN_PASSWORD_HASH" = "$INITIAL_PASSWORD_HASH" ] && [ -n "$EXISTING_SITE_JSON" ]; then
    # The shipped hash belongs to the first sign-in. An update must not bring it back.
    CURRENT_HASH="$(az rest --method post --url "https://management.azure.com${WEBAPP_ARM_ID}/config/appsettings/list?api-version=2023-12-01" --query "properties.ADMIN_PASSWORD_HASH" -o tsv | tr -d '\r')"
    if [[ "$CURRENT_HASH" =~ ^(pbkdf2_sha256|scrypt): ]]; then ADMIN_PASSWORD_HASH="$CURRENT_HASH"; fi
  fi
  if ! [[ "$ADMIN_PASSWORD_HASH" =~ ^(pbkdf2_sha256|scrypt): ]]; then
    echo "[ERROR] Invalid adminPasswordHash. Use 'pbkdf2_sha256:<iterations>:<salt_hex>:<dk_hex>' or 'scrypt:N:r:p:salt:digest'." >&2
    exit 1
  fi
fi

DEPLOY_WEBAPP_PE="$ENABLE_WEBAPP_PE"
PRE_EXISTING_WEBAPP_PE_ID=""
SKIP_DIAG_SETTINGS="false"
SITES_DNS_ID=""; BLOB_DNS_ID=""; VAULT_DNS_ID=""

ALL_PES_JSON="[]"
if [ -n "$EXISTING_STORAGE_ID" ] || [ -n "$EXISTING_KV_ID" ] || [ -n "$PE_SUBNET_ID" ]; then
  ALL_PES_JSON="$(az network private-endpoint list -o json 2>/dev/null || echo "[]")"
fi

# Prints the id of a Private DNS zone that is linked to the VNet of the Private Endpoints. In KT the
# zones live in a hub subscription and Azure Policy registers the records, so nothing is found here.
linked_dns_zone() {
  local zone_id zone_rg linked
  while IFS=$'\t' read -r zone_id zone_rg; do
    [ -z "$zone_id" ] && continue
    linked="$(az network private-dns link vnet list -g "$zone_rg" -z "$1" --query "[].virtualNetwork.id" -o tsv 2>/dev/null </dev/null | tr -d '\r' || true)"
    if grep -qixF -- "$PE_VNET_ID" <<<"$linked"; then printf '%s' "$zone_id"; return 0; fi
  done < <(az network private-dns zone list --query "[?name=='$1'].[id,resourceGroup]" -o tsv 2>/dev/null | tr -d '\r')
  return 0
}
if [ -n "$PE_SUBNET_ID" ]; then
  PE_VNET_ID="${PE_SUBNET_ID%%/subnets/*}"
  SITES_DNS_ID="$(linked_dns_zone privatelink.azurewebsites.net)"
  BLOB_DNS_ID="$(linked_dns_zone privatelink.blob.core.windows.net)"
  VAULT_DNS_ID="$(linked_dns_zone privatelink.vaultcore.azure.net)"
fi

# Prints "true" for a resource that is closed to the internet and has no Private Endpoint yet.
lacks_private_endpoint() {
  local id="$1" api_version="$2" group="$3" closed=""
  if [ -n "$id" ] && [ -n "$PE_SUBNET_ID" ] && [ "$CREATE_MISSING_SHARED_PES" = "true" ]; then
    closed="$(az resource show --ids "$id" --api-version "$api_version" --query "properties.publicNetworkAccess=='Disabled' || properties.networkAcls.defaultAction=='Deny'" -o tsv | tr -d '\r')"
  fi
  if [ "$(lower "$closed")" != "true" ]; then echo "false"; return 0; fi
  printf '%s' "$ALL_PES_JSON" | "$PY_HELPER" -c '
import json, sys
target, group = sys.argv[1].lower(), sys.argv[2]
have = {str(g).lower() for pe in json.load(sys.stdin) or [] if pe.get("provisioningState") in (None, "Succeeded")
        for c in (pe.get("privateLinkServiceConnections") or []) + (pe.get("manualPrivateLinkServiceConnections") or [])
        if str(c.get("privateLinkServiceId") or "").lower() == target for g in (c.get("groupIds") or [])}
print("false" if group in have else "true")
' "$id" "$group" | tr -d '\r'
}
CREATE_ST_PE="$(lacks_private_endpoint "$EXISTING_STORAGE_ID" 2025-06-01 blob)"
CREATE_KV_PE="$(lacks_private_endpoint "$EXISTING_KV_ID" 2023-07-01 vault)"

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
  # Azure refuses a second setting that sends the same logs to the same workspace.
  OTHER_DIAG="$(az rest --method get --url "https://management.azure.com${WEBAPP_ARM_ID}/providers/Microsoft.Insights/diagnosticSettings?api-version=2021-05-01-preview" --query "(value || @)[].[properties.workspaceId, name]" -o tsv 2>/dev/null | tr -d '\r' \
    | awk -F'\t' -v law="$(lower "$EXISTING_LAW_ID")" -v own="diag-$(lower "$NAME")" 'tolower($1) == law && tolower($2) != own' || true)"
  [ -n "$OTHER_DIAG" ] && SKIP_DIAG_SETTINGS="true"
fi

COMPILED_JSON="$HERE/azuredeploy.json"
BICEP_MAIN="$HERE/main.bicep"
TEMPLATE_FILE="$COMPILED_JSON"
[ ! -f "$TEMPLATE_FILE" ] && TEMPLATE_FILE="$BICEP_MAIN"

if [[ "$FOUNDRY_ENDPOINT" =~ ^https://([^./]+)\.services\.ai\.azure\.com/api/projects/([^/?#]+) ]]; then
  FD_ACCOUNT_NAME="${BASH_REMATCH[1]}"
  FD_PROJECT_NAME="${BASH_REMATCH[2]}"
  # Names compare without regard to case, which the queries of the Azure CLI cannot do.
  FD_ACCOUNT="$(az resource list --resource-type Microsoft.CognitiveServices/accounts --query "[].[name, id, resourceGroup, location]" -o tsv 2>/dev/null | tr -d '\r' \
    | awk -F'\t' -v name="$(lower "$FD_ACCOUNT_NAME")" 'tolower($1) == name { print $2 "\t" $3 "\t" $4 }' || true)"
  if [ -z "$FD_ACCOUNT" ]; then
    echo "[WARN] Foundry account '$FD_ACCOUNT_NAME' is not visible in this subscription. Its project '$FD_PROJECT_NAME' and the model deployment '$FOUNDRY_MODEL_DEPLOYMENT' must exist already." >&2
  else
    IFS=$'\t' read -r FD_ACCOUNT_ID FD_ACCOUNT_RG FD_ACCOUNT_LOC <<<"$FD_ACCOUNT"
    FD_PROJ_URL="https://management.azure.com${FD_ACCOUNT_ID}/projects/${FD_PROJECT_NAME}?api-version=2025-04-01-preview"
    if az rest --method get --url "$FD_PROJ_URL" -o none >/dev/null 2>&1; then
      echo "==> Shared Foundry '$FD_ACCOUNT_NAME': project '$FD_PROJECT_NAME' exists."
    elif [ "$WHAT_IF_ONLY" -eq 1 ]; then
      echo "==> [What-If] Foundry project '$FD_PROJECT_NAME' does not exist yet under '$FD_ACCOUNT_NAME'; will create on deployment."
    else
      echo "==> Creating AzBrief Foundry project '$FD_PROJECT_NAME' under shared Foundry '$FD_ACCOUNT_NAME'..."
      AI_RG_TAGS="$(az group show -n "$FD_ACCOUNT_RG" --query tags -o json 2>/dev/null || echo "{}")"
      FD_PROJ_BODY="$(mktemp)"
      "$PY_HELPER" -c '
import json, sys
rg_tags = json.loads(sys.argv[1] or "{}")
extra_tags = json.loads(sys.argv[2] or "{}")
tags = {k: str(v) for k, v in rg_tags.items() if not str(k).lower().startswith("hidden-")}
for k, v in extra_tags.items():
    if not str(k).lower().startswith("hidden-"):
        tags[str(k)] = str(v)
tags["Application"] = sys.argv[3]
if "Name" in tags:
    tags["Name"] = sys.argv[4]
body = {
    "kind": "AIServices",
    "location": sys.argv[5],
    "tags": tags,
    "identity": {"type": "SystemAssigned"},
    "properties": {
        "displayName": "AzBrief Enterprise",
        "description": "Azure Update Intelligence Agent project on shared Foundry",
    },
}
json.dump(body, open(sys.argv[6], "w", encoding="utf-8"))
' "$AI_RG_TAGS" "$EXTRA_TAGS_JSON" "$APP_SLUG" "$FD_PROJECT_NAME" "$FD_ACCOUNT_LOC" "$FD_PROJ_BODY"
      if az rest --method put --url "$FD_PROJ_URL" --body "@$FD_PROJ_BODY" -o none >/dev/null 2>&1; then
        echo "    Created Foundry project '$FD_PROJECT_NAME'."
      else
        echo "[WARN] Could not create Foundry project '$FD_PROJECT_NAME' under '$FD_ACCOUNT_NAME' with current permissions. Ask the AI RG owner to create it." >&2
      fi
      rm -f "$FD_PROJ_BODY"
    fi

    if FD_MODEL="$(az cognitiveservices account deployment show -g "$FD_ACCOUNT_RG" -n "$FD_ACCOUNT_NAME" --deployment-name "$FOUNDRY_MODEL_DEPLOYMENT" --query "[properties.model.name, properties.model.version, sku.name, to_string(sku.capacity)] | join(' ', @)" -o tsv 2>/dev/null | tr -d '\r')" && [ -n "$FD_MODEL" ]; then
      FD_CAPACITY="${FD_MODEL##* }"
      echo "==> Model deployment '$FOUNDRY_MODEL_DEPLOYMENT' exists (${FD_MODEL% *}, capacity=$FD_CAPACITY)."
      if [[ "$FD_MODEL" != *Provisioned* ]] && [ "$FD_CAPACITY" -lt 100 ] 2>/dev/null; then
        echo "[WARN] Raise the capacity of '$FOUNDRY_MODEL_DEPLOYMENT' to at least 100 (100,000 tokens per minute). Updates with long documents fail below that." >&2
      fi
    elif [[ ! "$FOUNDRY_MODEL_DEPLOYMENT" =~ (^|-)gpt-6-luna$ ]]; then
      echo "[WARN] Model deployment '$FOUNDRY_MODEL_DEPLOYMENT' was not found under '$FD_ACCOUNT_NAME'. Create it or set 'foundryModelDeployment' to an existing deployment." >&2
    elif [ "$WHAT_IF_ONLY" -eq 1 ]; then
      echo "==> [What-If] Model deployment '$FOUNDRY_MODEL_DEPLOYMENT' does not exist yet; will create it on deployment."
    else
      # A deployment below 100,000 tokens per minute rejects updates with long documents.
      FD_MODEL_CREATED=0
      for capacity in 200 100; do
        echo "==> Creating model deployment '$FOUNDRY_MODEL_DEPLOYMENT' (2026-09-22, GlobalStandard, capacity=$capacity) under '$FD_ACCOUNT_NAME'..."
        if az cognitiveservices account deployment create -g "$FD_ACCOUNT_RG" -n "$FD_ACCOUNT_NAME" --deployment-name "$FOUNDRY_MODEL_DEPLOYMENT" \
          --model-name gpt-6-luna --model-version 2026-09-22 --model-format OpenAI --sku-name GlobalStandard --sku-capacity "$capacity" -o none; then
          FD_MODEL_CREATED=1
          break
        fi
      done
      if [ "$FD_MODEL_CREATED" -eq 0 ]; then
        echo "[WARN] Could not create the model deployment (permission or quota). Ask the AI RG owner to create '$FOUNDRY_MODEL_DEPLOYMENT' with a capacity of at least 100, or set 'foundryModelDeployment' to an existing deployment." >&2
      fi
    fi
  fi
fi

RG_TAGS_JSON="$(az group show -n "$RESOURCE_GROUP" --query tags -o json 2>/dev/null || echo "{}")"
PARAM_FILE="$(mktemp)"
TEMP_SCM_OPENED=0
RESTORE_POST_CHANGE_PENDING=0
eval "$("$PY_HELPER" -c '
import json, shlex, sys
ips = [x.strip() for x in sys.argv[1].split(",") if x.strip()]
main_vnet = json.loads(sys.argv[2] or "[]")
scm_vnet = json.loads(sys.argv[3] or "[]")
ip_rules = [{"name": f"allow-client-{i+1}", "ipAddress": x if "/" in x else f"{x}/32", "action": "Allow", "priority": 100 + i*10} for i, x in enumerate(ips)]
main_all = json.dumps(ip_rules + main_vnet)
scm_all = json.dumps(ip_rules + scm_vnet)
print(f"PERMANENT_MAIN_RULES_JSON={shlex.quote(main_all)}")
print(f"PERMANENT_SCM_RULES_JSON={shlex.quote(scm_all)}")
' "$ALLOWED_IP_CIDRS" "$EXISTING_MAIN_VNET_RULES_JSON" "$EXISTING_SCM_VNET_RULES_JSON")"

USE_DISABLED_SANDWICH="false"
if [ "$WEBAPP_PUBLIC_ACCESS" = "Enabled" ] && { [ "$IS_KT_STG_CLOUDWIZ" = "true" ] || [ "$PERMANENT_MAIN_RULES_JSON" != "[]" ] || [ "$PERMANENT_SCM_RULES_JSON" != "[]" ]; }; then
  USE_DISABLED_SANDWICH="true"
fi
ARM_WEBAPP_PUBLIC_ACCESS="$WEBAPP_PUBLIC_ACCESS"
[ "$USE_DISABLED_SANDWICH" = "true" ] && ARM_WEBAPP_PUBLIC_ACCESS="Disabled"

restore_select_vnet_and_ips() {
  local allow_fail="${1:-0}"
  local restore_body
  restore_body="$(mktemp)"
  "$PY_HELPER" -c '
import json, sys
loc, main_r, scm_r = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
json.dump({"location": loc, "properties": {"publicNetworkAccess": "Enabled", "siteConfig": {
    "publicNetworkAccess": "Enabled", "ipSecurityRestrictions": main_r, "ipSecurityRestrictionsDefaultAction": "Deny",
    "scmIpSecurityRestrictions": scm_r, "scmIpSecurityRestrictionsDefaultAction": "Deny", "scmIpSecurityRestrictionsUseMain": False
}}}, open(sys.argv[4], "w", encoding="utf-8"))
' "$LOCATION" "$PERMANENT_MAIN_RULES_JSON" "$PERMANENT_SCM_RULES_JSON" "$restore_body"
  if [ "$allow_fail" -eq 1 ]; then
    az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$restore_body" -o none >/dev/null 2>&1 || true
  else
    az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$restore_body" -o none
    for _ in $(seq 1 8); do
      CUR_PNA="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.publicNetworkAccess -o tsv 2>/dev/null | tr -d '\r' || true)"
      [ "$CUR_PNA" = "Enabled" ] && break
      sleep 3
    done
  fi
  rm -f "$restore_body"
}

cleanup_all() {
  rm -f "$PARAM_FILE"
  if [ "$TEMP_SCM_OPENED" -eq 1 ]; then
    echo "==> Removing temporary caller SCM rule while preserving configured access (publicNetworkAccess=$WEBAPP_PUBLIC_ACCESS)..."
    local restore_body
    restore_body="$(mktemp)"
    "$PY_HELPER" -c '
import json, sys
pna, loc, main_r, scm_r = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), json.loads(sys.argv[4])
def_act = "Deny" if (pna == "Disabled" or main_r or scm_r) else "Allow"
json.dump({"location": loc, "properties": {"publicNetworkAccess": pna, "siteConfig": {
    "publicNetworkAccess": pna, "ipSecurityRestrictions": main_r, "ipSecurityRestrictionsDefaultAction": def_act,
    "scmIpSecurityRestrictions": scm_r, "scmIpSecurityRestrictionsDefaultAction": def_act, "scmIpSecurityRestrictionsUseMain": False
}}}, open(sys.argv[5], "w", encoding="utf-8"))
' "$WEBAPP_PUBLIC_ACCESS" "$LOCATION" "$PERMANENT_MAIN_RULES_JSON" "$PERMANENT_SCM_RULES_JSON" "$restore_body"
    az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$restore_body" -o none >/dev/null 2>&1 || true
    rm -f "$restore_body"
  elif [ "$RESTORE_POST_CHANGE_PENDING" -eq 1 ] && [ -n "$EXISTING_SITE_JSON" ]; then
    echo "==> Restoring App Service Public Network Access to 'Select Virtual Network and IP Addresses' after interrupted change..."
    restore_select_vnet_and_ips 1
  fi
}
trap cleanup_all EXIT

DO_RBAC="false"
[ "$ASSIGN_RBAC" -eq 1 ] && [ "$SKIP_RBAC" -eq 0 ] && DO_RBAC="true"

"$PY_HELPER" - "$PARAM_FILE" "$RG_TAGS_JSON" "$EXTRA_TAGS_JSON" "$CREATE_ST_PE" "$ALLOWED_IP_CIDRS" \
  "$LOCATION" "$NAME" "$PYTHON_VERSION" "$PLAN_SKU" "$ENABLE_ALWAYS_ON" \
  "$EXISTING_PLAN_ID" "$EXISTING_STORAGE_ID" "$EXISTING_KV_ID" "$EXISTING_LAW_ID" \
  "$STORAGE_NAMESPACE" "$ARM_WEBAPP_PUBLIC_ACCESS" "$([ "$ORYX_BUILD" -eq 1 ] && echo true || echo false)" \
  "$([ "$PUBLIC_STORAGE" -eq 1 ] && echo false || echo true)" "$AUTH_PROVIDER" "$USE_KV_SECRET" "$ADMIN_USERNAME" "$ADMIN_PASSWORD_HASH" "$ADMIN_PASSWORD" \
  "${ENTRA_TENANT_ID:-$TENANT_ID}" "$ENTRA_CLIENT_ID" "$OPERATOR_OBJECT_IDS" \
  "$TARGET_SUBSCRIPTION_IDS" "$FOUNDRY_ENDPOINT" "$FOUNDRY_MODEL_DEPLOYMENT" \
  "$SCHEDULE_CRON" "$ENABLE_MAIL" "$EMAIL_SENDER" "$EMAIL_RECIPIENT" "$MAIL_LOGIC_SECRET" \
  "$VNET_SUBNET_ID" "$VNET_ROUTE_ALL" "$PE_SUBNET_ID" "$PE_RESOURCE_GROUP" "$DEPLOY_WEBAPP_PE" "$CREATE_KV_PE" \
  "$SITES_DNS_ID" "$BLOB_DNS_ID" "$VAULT_DNS_ID" \
  "$SKIP_DIAG_SETTINGS" "$APP_SLUG" "$MANAGED_IDENTITY_NAME" "$EXISTING_MI_ID" "$DEDICATED_KV_NAME" "$APP_SETTINGS_JSON" <<'PY'
import json, sys
a = sys.argv[1:]
rg_tags = json.loads(a[1] or "{}") or {}
extra_tags = json.loads(a[2] or "{}") or {}
allowed_ips = [x.strip() for x in a[4].split(",") if x.strip()]
tags = {"Application": a[44], "HostingPlatform": "app-service"}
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
        "managedIdentityName": {"value": a[45]},
        "existingManagedIdentityId": {"value": a[46]},
        "existingStorageAccountId": {"value": a[11]},
        "existingKeyVaultId": {"value": a[12]},
        "dedicatedKeyVaultName": {"value": a[47]},
        "existingLogAnalyticsWorkspaceId": {"value": a[13]},
        "skipDiagnosticSettings": {"value": b(a[43])},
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
        "foundryModelDeployment": {"value": a[28]},
        "scheduleCronExpression": {"value": a[29]},
        "enableMail": {"value": b(a[30])},
        "emailSenderAddress": {"value": a[31]},
        "emailRecipientAddress": {"value": a[32]},
        "mailLogicAppSecretName": {"value": a[33]},
        "vnetIntegrationSubnetId": {"value": a[34]},
        "vnetRouteAllEnabled": {"value": b(a[35])},
        "privateEndpointSubnetId": {"value": a[36]},
        "privateEndpointResourceGroup": {"value": a[37]},
        "enableWebAppPrivateEndpoint": {"value": b(a[38])},
        "createStoragePrivateEndpoint": {"value": b(a[3])},
        "createKeyVaultPrivateEndpoint": {"value": b(a[39])},
        "sitesPrivateDnsZoneId": {"value": a[40]},
        "blobPrivateDnsZoneId": {"value": a[41]},
        "vaultPrivateDnsZoneId": {"value": a[42]},
        "tags": {"value": tags},
        # App settings are text. Everything else in the configuration file is written as JSON.
        "appSettings": {"value": {
            k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(",", ":"))
            for k, v in json.loads(a[48]).items()
        }},
    },
}
json.dump(params, open(a[0], "w", encoding="utf-8"))
PY

echo "==> Validating infrastructure changes with ARM what-if..."
az deployment group what-if -g "$RESOURCE_GROUP" --name "${APP_SLUG}-appservice-preview" --template-file "$TEMPLATE_FILE" --parameters "@$PARAM_FILE"
[ "$WHAT_IF_ONLY" -eq 1 ] && exit 0

if [ "$USE_DISABLED_SANDWICH" = "true" ]; then
  RESTORE_POST_CHANGE_PENDING=1
  if [ -n "$EXISTING_SITE_JSON" ]; then
    EX_CUR_PNA="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.publicNetworkAccess -o tsv 2>/dev/null | tr -d '\r' || true)"
    if [ -n "$EX_CUR_PNA" ] && [ "$EX_CUR_PNA" != "Disabled" ]; then
      echo "==> Switching App Service Public Network Access to 'Disabled' before configuration changes (Azure Policy compliance)..."
      DIS_BODY="$(mktemp)"
      "$PY_HELPER" -c '
import json, sys
loc, main_r, scm_r = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
json.dump({"location": loc, "properties": {"publicNetworkAccess": "Disabled", "siteConfig": {
    "publicNetworkAccess": "Disabled", "ipSecurityRestrictions": main_r, "ipSecurityRestrictionsDefaultAction": "Deny",
    "scmIpSecurityRestrictions": scm_r, "scmIpSecurityRestrictionsDefaultAction": "Deny", "scmIpSecurityRestrictionsUseMain": False
}}}, open(sys.argv[4], "w", encoding="utf-8"))
' "$LOCATION" "$PERMANENT_MAIN_RULES_JSON" "$PERMANENT_SCM_RULES_JSON" "$DIS_BODY"
      az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$DIS_BODY" -o none
      rm -f "$DIS_BODY"
      for _ in $(seq 1 8); do
        CUR_DIS_PNA="$(az resource show --ids "$WEBAPP_ARM_ID" --api-version 2023-12-01 --query properties.publicNetworkAccess -o tsv 2>/dev/null | tr -d '\r' || true)"
        [ "$CUR_DIS_PNA" = "Disabled" ] && break
        sleep 3
      done
    fi
  fi
fi

echo "==> Deploying App Service ARM template (with Public Network Access = Disabled)..."
DEPLOY_JSON="$(az deployment group create -g "$RESOURCE_GROUP" --name "${APP_SLUG}-appservice-$(date -u +%Y%m%d%H%M%S)" --template-file "$TEMPLATE_FILE" --parameters "@$PARAM_FILE" --query properties.outputs -o json)"
PRINCIPAL_ID="$(printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)["principalId"]["value"])')"
HOST_NAME="$(printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)["webAppHostName"]["value"])')"
WEBAPP_PE_ID="$(printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; o=json.load(sys.stdin); print(o.get("webAppPrivateEndpointId",{}).get("value","") or sys.argv[1])' "$PRE_EXISTING_WEBAPP_PE_ID")"

deploy_output() { printf '%s' "$DEPLOY_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]]["value"])' "$1"; }
STORAGE_ID="$(deploy_output storageAccountId)"
KEY_VAULT_ID="$(deploy_output keyVaultId)"
# The roles of the managed identity (name, ID, scope): assigned here on request, otherwise printed as
# commands at the end.
app_roles() {
  local reader="acdd72a7-3385-48ef-bd42-f606fba81ae7" foundry="${FD_ACCOUNT_ID:-<Foundry account>}" sub
  for sub in ${TARGET_SUBSCRIPTION_IDS//,/ }; do printf 'Reader\t%s\t/subscriptions/%s\n' "$reader" "$sub"; done
  if [ -z "$TARGET_SUBSCRIPTION_IDS" ] && [ "$DO_RBAC" = "true" ]; then
    printf 'Reader\t%s\t/subscriptions/%s\n' "$reader" "$CURRENT_SUB"
  elif [ -z "$TARGET_SUBSCRIPTION_IDS" ]; then
    printf 'Reader (or once for each subscription: /subscriptions/<ID>)\t%s\t%s\n' "$reader" "/providers/Microsoft.Management/managementGroups/<management group>"
  fi
  # On the account, Foundry User would also open the projects of other applications.
  printf 'Foundry User (formerly Azure AI User)\t%s\t%s\n' "53ca6127-db72-4b80-b1b0-d745d6d5456d" "$foundry/projects/${FD_PROJECT_NAME:-<project>}"
  printf 'Reader\t%s\t%s\n' "$reader" "$foundry"
  printf 'Storage Blob Data Contributor\t%s\t%s\n' "ba92f5b4-2d11-453d-a403-e96b0029c9fe" "$STORAGE_ID/blobServices/default/containers/$(deploy_output storageContainerName)"
  if [ -n "$KEY_VAULT_ID" ]; then printf 'Key Vault Secrets User\t%s\t%s\n' "4633458b-17de-408a-b874-0445c86b69e6" "$KEY_VAULT_ID"; fi
}
if [ "$DO_RBAC" = "true" ]; then
  # The CLI accepts an assignment that an administrator made before; an ARM deployment fails on it.
  echo "==> Assigning roles to the managed identity..."
  while IFS=$'\t' read -r role_name role_id role_scope; do
    case "$role_scope" in *"<"*) continue ;; esac
    if az role assignment create --assignee-object-id "$PRINCIPAL_ID" --assignee-principal-type ServicePrincipal --role "$role_id" --scope "$role_scope" -o none </dev/null; then
      echo "    $role_name on $role_scope"
    else
      echo "[WARN] Could not assign $role_name on $role_scope." >&2
    fi
  done < <(app_roles)
fi

# Changes of the configuration belong here, while public access is off (KT Azure Policy).
REFRESH_URL="https://management.azure.com${WEBAPP_ARM_ID}/config/configreferences/appsettings/refresh?api-version=2023-12-01"
az rest --method post --url "$REFRESH_URL" -o none >/dev/null 2>&1 || true

[ "$GENERATED_PASSWORD" -eq 1 ] && echo "==> Generated admin password (stored in dedicated Key Vault, shown once): $ADMIN_PASSWORD"

if [ -z "$PACKAGE_PATH" ]; then
  if [ -f "$HERE/${APP_SLUG}.zip" ]; then
    PACKAGE_PATH="$HERE/${APP_SLUG}.zip"
  elif [ -n "$ROOT" ]; then
    PACKAGE_PATH="$ROOT/artifacts/appservice/${APP_SLUG}.zip"
    if [ "$SKIP_BUILD" -eq 0 ] || [ ! -f "$PACKAGE_PATH" ]; then
      bash "$HERE/build-package.sh" --output "$PACKAGE_PATH" --python-version "$PYTHON_VERSION"
    fi
  fi
fi
[ -f "$PACKAGE_PATH" ] || { echo "[ERROR] No package '${PACKAGE_PATH:-${APP_SLUG}.zip}' found beside deploy-appservice.sh." >&2; exit 1; }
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

if [ "$USE_DISABLED_SANDWICH" = "true" ]; then
  echo "==> Restoring App Service Public Network Access to 'Select Virtual Network and IP Addresses' ($ALLOWED_IP_CIDRS) after configuration changes..."
  restore_select_vnet_and_ips 0
  RESTORE_POST_CHANGE_PENDING=0
fi

# A proxy can leave through several addresses, and IP services may report another one than App
# Service sees. App Service names the address it refuses, so that address counts as well.
CALLER_IPS_CSV=""
add_caller_ip() {
  if [[ "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] && [[ ",$CALLER_IPS_CSV," != *",$1,"* ]]; then
    CALLER_IPS_CSV="${CALLER_IPS_CSV:+$CALLER_IPS_CSV,}$1"
  fi
}
scm_reachable() {
  local token answer reachable=1
  token="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
  for _ in 1 2 3 4 5; do
    answer="$(curl -4 -sS -D - -o /dev/null -w 'status=%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $token" "https://${NAME}.scm.azurewebsites.net/api/deployments" 2>/dev/null | tr -d '\r' || true)"
    add_caller_ip "$(sed -n 's/^[Xx]-[Mm][Ss]-[Ff]orbidden-[Ii][Pp]: *//p' <<<"$answer")"
    case "$answer" in
      *status=200) ;;
      *status=000|"") return 1 ;;
      *) reachable=0 ;;
    esac
  done
  [ "$reachable" -eq 1 ]
}
open_scm_for_deployer() {
  echo "==> Temporarily allowing deployer IP (${CALLER_IPS_CSV}) on Kudu SCM alongside permanent IP allowlist (DefaultAction=Deny)..."
  local open_body
  open_body="$(mktemp)"
  "$PY_HELPER" -c '
import json, sys
loc, ips_csv, main_r, scm_r = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), json.loads(sys.argv[4])
ips = [x.strip() for x in ips_csv.split(",") if x.strip()]
temp_rules = [{"name": f"temp-deployer-scm-{i+1}", "ipAddress": f"{ip}/32", "action": "Allow", "priority": 80 + i} for i, ip in enumerate(ips)]
scm_rules = temp_rules + scm_r
json.dump({"location": loc, "properties": {"publicNetworkAccess": "Enabled", "siteConfig": {
    "publicNetworkAccess": "Enabled", "ipSecurityRestrictions": main_r, "ipSecurityRestrictionsDefaultAction": "Deny",
    "scmIpSecurityRestrictions": scm_rules, "scmIpSecurityRestrictionsDefaultAction": "Deny", "scmIpSecurityRestrictionsUseMain": False
}}}, open(sys.argv[5], "w", encoding="utf-8"))
' "$LOCATION" "$CALLER_IPS_CSV" "$PERMANENT_MAIN_RULES_JSON" "$PERMANENT_SCM_RULES_JSON" "$open_body"
  az rest --method patch --url "https://management.azure.com${WEBAPP_ARM_ID}?api-version=2023-12-01" --body "@$open_body" -o none
  rm -f "$open_body"
  TEMP_SCM_OPENED=1
}

DEPLOY_MODE="kudu_temp_scm_ip"
RESOLVE_ARGS=()
# Restored access rules take a while to apply.
for _ in 1 2 3 4 5 6; do
  if scm_reachable; then DEPLOY_MODE="kudu_direct"; break; fi
  if [ -n "$WEBAPP_PE_IP" ]; then
    TOKEN="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
    CODE_RES="$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 4 --max-time 15 --resolve "${NAME}.scm.azurewebsites.net:443:${WEBAPP_PE_IP}" -H "Authorization: Bearer $TOKEN" "https://${NAME}.scm.azurewebsites.net/api/deployments" || echo "000")"
    if [ "$CODE_RES" = "200" ]; then
      DEPLOY_MODE="kudu_resolve"
      RESOLVE_ARGS=(--resolve "${NAME}.scm.azurewebsites.net:443:${WEBAPP_PE_IP}")
      break
    fi
  fi
  sleep 6
done

if [ "$DEPLOY_MODE" = "kudu_temp_scm_ip" ]; then
  if [ "$ALLOW_IP_RULES" -eq 0 ]; then
    echo "[ERROR] Cannot reach Kudu Private Endpoint for '$NAME' from this network, and temporary SCM IP allowlisting is strictly forbidden outside sub-az01-og084902-stg-cloudwiz ($KT_STG_CLOUDWIZ_SUB_ID). Run from an internal VNet/Jumpbox." >&2
    exit 1
  fi
  for ip_svc in "https://api.ipify.org" "https://ifconfig.me/ip" "https://checkip.amazonaws.com"; do
    add_caller_ip "$(curl -4 -fsS --connect-timeout 4 --max-time 8 "$ip_svc" 2>/dev/null | tr -d '\r\n ' || true)"
  done
  [ -z "$CALLER_IPS_CSV" ] && { echo "[ERROR] Cannot reach Kudu SCM for '$NAME' and could not detect caller IPv4." >&2; exit 1; }
  open_scm_for_deployer
  SCM_READY=0
  for _ in $(seq 1 15); do
    KNOWN_IPS="$CALLER_IPS_CSV"
    if scm_reachable; then SCM_READY=1; break; fi
    if [ "$CALLER_IPS_CSV" != "$KNOWN_IPS" ]; then open_scm_for_deployer; else sleep 6; fi
  done
  [ "$SCM_READY" -eq 1 ] || { echo "[ERROR] Kudu SCM did not become reachable for ${CALLER_IPS_CSV}." >&2; exit 1; }
fi

BEFORE_IDS="$(curl -4 -fsS ${RESOLVE_ARGS[@]+"${RESOLVE_ARGS[@]}"} -H "Authorization: Bearer $(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')" "https://${NAME}.scm.azurewebsites.net/api/deployments" 2>/dev/null | "$PY_HELPER" -c 'import json,sys; print(",".join(str(x.get("id","")) for x in (json.load(sys.stdin) or []) if x.get("id")))' || true)"

echo "==> Deploying ZIP directly to App Service Kudu ($DEPLOY_MODE — zero Storage Account access)..."
send_package() {
  local token
  token="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
  curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 15 --max-time 900 ${RESOLVE_ARGS[@]+"${RESOLVE_ARGS[@]}"} -X POST -H "Authorization: Bearer $token" -H "Content-Type: application/octet-stream" --data-binary "@$PACKAGE_PATH" "https://${NAME}.scm.azurewebsites.net/api/publish?type=zip&clean=true&restart=true&async=true" || echo "000"
}
for attempt in $(seq 1 5); do
  HTTP_CODE="$(send_package)"
  [[ "$HTTP_CODE" =~ ^20[0-9]$ ]] && break
  [ "$attempt" -eq 5 ] && { echo "[ERROR] Kudu ZIP upload failed (HTTP $HTTP_CODE)." >&2; exit 1; }
  if [ "$TEMP_SCM_OPENED" -eq 1 ]; then
    KNOWN_IPS="$CALLER_IPS_CSV"
    if ! scm_reachable && [ "$CALLER_IPS_CSV" != "$KNOWN_IPS" ]; then open_scm_for_deployer; fi
  fi
  sleep 15
done

echo "==> Waiting for Kudu extraction to finish..."
DEPLOYMENT_ID=""
for check in $(seq 1 90); do
  sleep 8
  TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
  DEPS="$(curl -4 -fsS ${RESOLVE_ARGS[@]+"${RESOLVE_ARGS[@]}"} -H "Authorization: Bearer $TOK" "https://${NAME}.scm.azurewebsites.net/api/deployments" 2>/dev/null || echo "[]")"
  STATE="$(printf '%s' "$DEPS" | "$PY_HELPER" -c '
import json, sys
before = set(x for x in sys.argv[1].split(",") if x)
items = [x for x in (json.load(sys.stdin) or []) if x.get("id") and (not before or str(x["id"]) not in before)]
if items and items[0].get("complete"):
    text, ident, begun = (items[0].get(key) for key in ("status_text", "id", "start_time"))
    print(f"ok:{ident}@{begun}" if items[0].get("status") == 4 else f"fail:{text}")
' "$BEFORE_IDS")"
  case "$STATE" in
    ok:*) DEPLOYMENT_ID="${STATE#ok:}"; DEPLOYED_AT="${DEPLOYMENT_ID#*@}"; DEPLOYMENT_ID="${DEPLOYMENT_ID%%@*}"; break ;;
    fail:*) echo "[ERROR] Kudu extraction failed: ${STATE#fail:}" >&2; exit 1 ;;
  esac
  # Kudu can restart once more after a change of the settings. The deployment it was unpacking then never
  # ends. While one is really running, Kudu refuses another upload.
  case "$check" in 30|60) echo "    No result yet; uploading the package again."; send_package >/dev/null ;; esac
done
if [ -z "$DEPLOYMENT_ID" ]; then echo "[ERROR] The ZIP deployment did not finish. Its state: https://${NAME}.scm.azurewebsites.net/api/deployments" >&2; exit 1; fi

# Waits until the new version runs, and says how that was confirmed. The app knows best, but this network
# may not be allowed to open it. ARM answers everywhere; it only keeps reporting a failure when the version
# before this one was broken. ('az webapp show --query state' stays 'Running' even while the app crashes.)
START_RESULT="unverified"
wait_app_start() {
  local answer code started status details silent=0 settled=0 app_answers
  local deadline=$((SECONDS + ${START_TIMEOUT_S:-720}))
  while :; do
    answer="$(curl -4 -sS -w '%{http_code}' --connect-timeout 8 --max-time 30 ${APP_RESOLVE_ARGS[@]+"${APP_RESOLVE_ARGS[@]}"} "$HEALTH_URL" 2>/dev/null || true)"
    code="${answer: -3}"
    started="$(printf '%s' "$answer" | sed -n 's/.*"started_at":"\([^"]*\)".*/\1/p')"
    # The previous version goes on answering until the new one is up, or has failed for a while.
    if [ "$code" = "200" ] && [[ "${started:0:19}" > "${DEPLOYED_AT:0:19}" ]]; then
      START_RESULT="the new version answers on /api/health"
      return 0
    fi
    # 403 or no connection comes from the network, not from the app.
    case "$code" in 403|000|"") app_answers=0 ;; *) app_answers=1 ;; esac

    answer="$(az rest --method get --url "https://management.azure.com${WEBAPP_ARM_ID}/deploymentStatus/${DEPLOYMENT_ID}?api-version=2023-12-01" -o json 2>/dev/null | "$PY_HELPER" -c '
import json, sys
try:
    props = (json.load(sys.stdin) or {}).get("properties") or {}
except ValueError:
    props = {}
print(props.get("status") or "")
print(" ".join(str(e.get("message") or "") for e in (props.get("errors") or [])))
' | tr -d '\r' || true)"
    status="$(printf '%s\n' "$answer" | sed -n 1p)"
    details="$(printf '%s\n' "$answer" | sed -n 2p)"
    if [ -n "$status" ]; then silent=0; else silent=$((silent + 1)); fi
    case "$status" in
      RuntimeSuccessful|RuntimeFailed|BuildFailed|BuildAborted|TimedOut) settled=$((settled + 1)) ;;
      *) settled=0 ;;
    esac
    if [ "$settled" -ge 5 ] || { [ "$settled" -gt 0 ] && [ "$app_answers" -eq 0 ]; }; then break; fi
    if [ "$silent" -ge 5 ] && [ "$app_answers" -eq 0 ]; then return 0; fi
    if [ "$SECONDS" -ge "$deadline" ]; then break; fi
    sleep 8
  done
  if [ "$status" = "RuntimeSuccessful" ] && { [ "$code" = "200" ] || [ "$app_answers" -eq 0 ]; }; then
    START_RESULT="confirmed by the platform"
    return 0
  fi

  if [ "$status" = "RuntimeSuccessful" ]; then
    echo "[ERROR] The app started, but $HEALTH_URL answers HTTP $code." >&2
  elif [ "$settled" -gt 0 ]; then
    echo "[ERROR] The app did not start ($status). $details" >&2
  else
    echo "[ERROR] The app did not start within 12 minutes." >&2
  fi
  if [ "$settled" -gt 0 ] && [ "$app_answers" -eq 0 ]; then
    echo "        If the version before this one was broken, this can be wrong: HTTP 200 on $HEALTH_URL from an allowed network proves that the app runs." >&2
  fi
  echo "        Read the log: az webapp log tail -g $RESOURCE_GROUP -n $NAME. In Log Analytics: AppServiceConsoleLogs | where _ResourceId endswith '/sites/$NAME' | order by TimeGenerated desc" >&2
  exit 1
}

# App Service keeps a Key Vault reference that it could not read for 24 hours, even over a restart, and a
# new role takes minutes to apply. The app restarts by itself once a refresh brings another value.
wait_vault_references() {
  local failed="" name status try
  for try in $(seq 1 20); do
    if [ "$try" -gt 1 ]; then sleep 30; fi
    failed="$(az rest --method post --url "$REFRESH_URL" --query "value[?properties.status!='Resolved'].[name, properties.status]" -o tsv 2>/dev/null | tr -d '\r' || printf 'the settings\tno answer\n')"
    # Waiting does not help when the secret itself is missing.
    if ! printf '%s' "$failed" | grep -v -E 'NotFound|InvalidSyntax' | grep -q .; then break; fi
  done
  while IFS=$'\t' read -r name status; do
    if [ -n "$name" ]; then echo "[WARN] The app cannot read $name: $status" >&2; fi
  done <<<"$failed"
}

HEALTH_URL="https://$HOST_NAME/api/health"
if [ "$NO_WAIT_HEALTH" -eq 0 ]; then
  echo "==> Waiting until the new version runs..."
  APP_RESOLVE_ARGS=()
  if [ "$DEPLOY_MODE" = "kudu_resolve" ]; then APP_RESOLVE_ARGS=(--resolve "${HOST_NAME}:443:${WEBAPP_PE_IP}"); fi
  wait_app_start
fi
if [ -n "$KEY_VAULT_ID" ] && [ "$DO_RBAC" = "true" ]; then
  echo "==> Waiting until the app can read the secrets in '${KEY_VAULT_ID##*/}'..."
  wait_vault_references
fi

if [ "$START_RESULT" = "unverified" ]; then
  echo "Deployment finished, but the app start is NOT verified."
  echo "  Open $HEALTH_URL from an allowed network. HTTP 200 means that the app is running."
else
  echo "Deployment succeeded ($START_RESULT)."
fi
echo "  URL: https://$HOST_NAME (Managed ID: $PRINCIPAL_ID)"
if [ "$DO_RBAC" = "false" ]; then
  echo "[For the RBAC administrator] Assign the roles of the managed identity (principalId=$PRINCIPAL_ID), then restart the app:"
  while IFS=$'\t' read -r role_name role_id role_scope; do
    echo "  # $role_name"
    echo "  az role assignment create --assignee-object-id $PRINCIPAL_ID --assignee-principal-type ServicePrincipal --role $role_id --scope '$role_scope'"
  done < <(app_roles)
  if [ -n "$KEY_VAULT_ID" ]; then
    echo "  # About 10 minutes later. A restart alone does not read the secrets again."
    echo "  az rest --method post --url '$REFRESH_URL'"
  fi
  echo "  az webapp restart -g $RESOURCE_GROUP -n $NAME"
elif [ -z "$TARGET_SUBSCRIPTION_IDS" ]; then
  echo "The app reads only subscription $CURRENT_SUB so far. Assign Reader on further subscriptions or their management group to inspect them."
fi
if [ "$ENABLE_MAIL" = "true" ] && [ -z "$MAIL_LOGIC_SECRET" ]; then
  echo "[For the Microsoft 365 administrator] Grant the Microsoft Graph application permission Mail.Send (b633e1c5-b582-4048-a93e-9f11b44c7e96) to principalId=$PRINCIPAL_ID, optionally limited to the sender mailbox '$EMAIL_SENDER' with Exchange Online Application RBAC."
fi
echo "Open https://$HOST_NAME/admin and select 'Run diagnostics' to publish the agents and verify every connection."
