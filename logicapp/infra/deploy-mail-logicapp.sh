#!/usr/bin/env bash
# KT Shared Multi-Tool Email Relay — Logic App Standard (WS1) Bash Deployment Script.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_HELPER=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then PY_HELPER="$cand"; break; fi
done

CONFIG_FILE=""
SUBSCRIPTION_ID=""
RESOURCE_GROUP="rg-az01-og084902-stg-cloudwiz-msp-common-01"
LOCATION="koreacentral"
LOGIC_APP_NAME="logic-az01-stg-cloudwiz-msp-mail-01"
WORKFLOW_PLAN_NAME="wsp-az01-stg-cloudwiz-msp-mail-01"
WORKFLOW_PLAN_SKU="WS1"
EXISTING_PLAN_ID=""
MANAGED_IDENTITY_NAME="id-az01-stg-cloudwiz-msp-mail-01"
STORAGE_ACCOUNT=""
KEY_VAULT=""
SECRET_NAME="shared-mail-relay-callback-url"
LAW_ID=""
PUBLIC_ACCESS="Disabled"
VNET_SUBNET_ID=""
VNET_ROUTE_ALL="false"
PE_SUBNET_ID=""
ENABLE_PE="true"
MAIL_ALLOWED_SENDERS=""
MAIL_DEFAULT_SENDER=""
MAIL_ALLOWED_CALLERS=""
CALLER_ENTRA_CLIENT_ID=""
WHAT_IF_ONLY=0
ASSIGN_RBAC=0

while [ $# -gt 0 ]; do
  case "$1" in
    --config|-c) CONFIG_FILE="$2"; shift 2 ;;
    --subscription|-s) SUBSCRIPTION_ID="$2"; shift 2 ;;
    --resource-group|-g) RESOURCE_GROUP="$2"; shift 2 ;;
    --name|-n) LOGIC_APP_NAME="$2"; shift 2 ;;
    --what-if) WHAT_IF_ONLY=1; shift ;;
    --assign-rbac) ASSIGN_RBAC=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -z "$CONFIG_FILE" ] && [ -f "$HERE/deploy.mail-logicapp.json" ] && CONFIG_FILE="$HERE/deploy.mail-logicapp.json"
if [ -n "$CONFIG_FILE" ]; then
  eval "$("$PY_HELPER" - "$CONFIG_FILE" <<'PY'
import json, re, shlex, sys
raw = [ln for ln in open(sys.argv[1], encoding="utf-8").splitlines() if not re.match(r"^\s*//", ln)]
cfg = json.loads("\n".join(raw))
s = lambda k, d="": str(cfg.get(k, d) if cfg.get(k) is not None else d)
for k, v in {
    "CFG_SUB": s("subscriptionId"),
    "CFG_RG": s("resourceGroup"),
    "CFG_LOC": s("location"),
    "CFG_NAME": s("logicAppName"),
    "CFG_PLAN": s("workflowPlanName"),
    "CFG_SKU": s("workflowPlanSku"),
    "CFG_EX_PLAN": s("existingWorkflowPlanId"),
    "CFG_MI": s("managedIdentityName"),
    "CFG_ST": s("storageAccount"),
    "CFG_KV": s("keyVault"),
    "CFG_SEC": s("callbackUrlKeyVaultSecretName"),
    "CFG_LAW": s("logAnalyticsWorkspace"),
    "CFG_PNA": s("logicAppPublicNetworkAccess"),
    "CFG_VNET": s("vnetIntegrationSubnetId"),
    "CFG_PE": s("privateEndpointSubnetId"),
    "CFG_SENDERS": s("mailAllowedSenders"),
    "CFG_DEF_SENDER": s("mailDefaultSender"),
    "CFG_CALLERS": s("mailAllowedCallers"),
    "CFG_ENTRA": s("callerEntraClientId"),
}.items():
    print(f"{k}={shlex.quote(v)}")
PY
)"
  [ -n "$CFG_SUB" ] && SUBSCRIPTION_ID="$CFG_SUB"
  [ -n "$CFG_RG" ] && RESOURCE_GROUP="$CFG_RG"
  [ -n "$CFG_LOC" ] && LOCATION="$CFG_LOC"
  [ -n "$CFG_NAME" ] && LOGIC_APP_NAME="$CFG_NAME"
  [ -n "$CFG_PLAN" ] && WORKFLOW_PLAN_NAME="$CFG_PLAN"
  [ -n "$CFG_SKU" ] && WORKFLOW_PLAN_SKU="$CFG_SKU"
  [ -n "$CFG_EX_PLAN" ] && EXISTING_PLAN_ID="$CFG_EX_PLAN"
  [ -n "$CFG_MI" ] && MANAGED_IDENTITY_NAME="$CFG_MI"
  [ -n "$CFG_ST" ] && STORAGE_ACCOUNT="$CFG_ST"
  [ -n "$CFG_KV" ] && KEY_VAULT="$CFG_KV"
  [ -n "$CFG_SEC" ] && SECRET_NAME="$CFG_SEC"
  [ -n "$CFG_LAW" ] && LAW_ID="$CFG_LAW"
  [ -n "$CFG_PNA" ] && PUBLIC_ACCESS="$CFG_PNA"
  [ -n "$CFG_VNET" ] && VNET_SUBNET_ID="$CFG_VNET"
  [ -n "$CFG_PE" ] && PE_SUBNET_ID="$CFG_PE"
  [ -n "$CFG_SENDERS" ] && MAIL_ALLOWED_SENDERS="$CFG_SENDERS"
  [ -n "$CFG_DEF_SENDER" ] && MAIL_DEFAULT_SENDER="$CFG_DEF_SENDER"
  [ -n "$CFG_CALLERS" ] && MAIL_ALLOWED_CALLERS="$CFG_CALLERS"
  [ -n "$CFG_ENTRA" ] && CALLER_ENTRA_CLIENT_ID="$CFG_ENTRA"
fi

[ -n "$SUBSCRIPTION_ID" ] && az account set --subscription "$SUBSCRIPTION_ID"
CURRENT_SUB="$(az account show --query id -o tsv | tr -d '\r')"
LOGIC_ARM_ID="/subscriptions/$CURRENT_SUB/resourceGroups/$RESOURCE_GROUP/providers/Microsoft.Web/sites/$LOGIC_APP_NAME"

PARAM_FILE="$(mktemp)"
TEMP_SCM_OPENED=0
cleanup() {
  rm -f "$PARAM_FILE" "${WF_ZIP:-}"
  if [ "$TEMP_SCM_OPENED" -eq 1 ]; then
    local rb
    rb="$(mktemp)"
    "$PY_HELPER" -c 'import json,sys; json.dump({"location":sys.argv[1],"properties":{"publicNetworkAccess":sys.argv[2],"siteConfig":{"publicNetworkAccess":sys.argv[2],"ipSecurityRestrictions":[],"ipSecurityRestrictionsDefaultAction":"Deny","scmIpSecurityRestrictions":[],"scmIpSecurityRestrictionsDefaultAction":"Deny","scmIpSecurityRestrictionsUseMain":False}}}, open(sys.argv[3],"w"))' "$LOCATION" "$PUBLIC_ACCESS" "$rb"
    az rest --method patch --url "https://management.azure.com${LOGIC_ARM_ID}?api-version=2023-12-01" --body "@$rb" -o none >/dev/null 2>&1 || true
    rm -f "$rb"
  fi
}
trap cleanup EXIT

"$PY_HELPER" - "$PARAM_FILE" "$LOCATION" "$LOGIC_APP_NAME" "$WORKFLOW_PLAN_NAME" "$WORKFLOW_PLAN_SKU" "$EXISTING_PLAN_ID" "$MANAGED_IDENTITY_NAME" "$STORAGE_ACCOUNT" "$LAW_ID" "$PUBLIC_ACCESS" "$VNET_SUBNET_ID" "$PE_SUBNET_ID" "$MAIL_ALLOWED_SENDERS" "$MAIL_DEFAULT_SENDER" "$MAIL_ALLOWED_CALLERS" "$CALLER_ENTRA_CLIENT_ID" "$ASSIGN_RBAC" <<'PY'
import json, sys
a = sys.argv[1:]
params = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {
        "location": {"value": a[1]},
        "logicAppName": {"value": a[2]},
        "workflowPlanName": {"value": a[3]},
        "workflowPlanSku": {"value": a[4]},
        "existingWorkflowPlanId": {"value": a[5]},
        "managedIdentityName": {"value": a[6]},
        "existingStorageAccountId": {"value": a[7]},
        "existingLogAnalyticsWorkspaceId": {"value": a[8]},
        "logicAppPublicNetworkAccess": {"value": a[9]},
        "vnetIntegrationSubnetId": {"value": a[10]},
        "privateEndpointSubnetId": {"value": a[11]},
        "mailAllowedSenders": {"value": a[12]},
        "mailDefaultSender": {"value": a[13]},
        "mailAllowedCallers": {"value": a[14]},
        "callerEntraClientId": {"value": a[15]},
        "assignDataPlaneRbac": {"value": a[16] == "1"},
    },
}
json.dump(params, open(a[0], "w", encoding="utf-8"))
PY

TEMPLATE="$HERE/azuredeploy.json"
[ ! -f "$TEMPLATE" ] && TEMPLATE="$HERE/main.bicep"

az deployment group what-if -g "$RESOURCE_GROUP" --name "shared-mail-logicapp-preview" --template-file "$TEMPLATE" --parameters "@$PARAM_FILE"
[ "$WHAT_IF_ONLY" -eq 1 ] && exit 0

OUT_JSON="$(az deployment group create -g "$RESOURCE_GROUP" --name "shared-mail-logicapp-$(date -u +%Y%m%d%H%M%S)" --template-file "$TEMPLATE" --parameters "@$PARAM_FILE" --query properties.outputs -o json)"
PRINCIPAL_ID="$(printf '%s' "$OUT_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)["principalId"]["value"])')"

WF_ZIP="$HERE/shared-mail-logicapp.zip"
if [ ! -f "$WF_ZIP" ]; then
  WF_ZIP="$(mktemp --suffix=.zip)"
  WF_ROOT="$HERE"
  [ -f "$HERE/../host.json" ] && WF_ROOT="$HERE/.."
  "$PY_HELPER" -c 'import pathlib,sys,time,zipfile; r=pathlib.Path(sys.argv[1]); z=zipfile.ZipFile(sys.argv[2],"w",zipfile.ZIP_DEFLATED); t=time.gmtime()[:6]; [z.writestr(zipfile.ZipInfo(p,t),(r/p).read_bytes()) for p in ("host.json","connections.json","send-mail/workflow.json")]; z.close()' "$WF_ROOT" "$WF_ZIP"
fi

TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
CODE="$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $TOK" "https://${LOGIC_APP_NAME}.scm.azurewebsites.net/api/deployments" || echo "000")"
if [ "$CODE" != "200" ]; then
  CIP="$(curl -4 -fsS https://api.ipify.org)"
  OB="$(mktemp)"
  "$PY_HELPER" -c 'import json,sys; json.dump({"location":sys.argv[1],"properties":{"publicNetworkAccess":"Enabled","siteConfig":{"publicNetworkAccess":"Enabled","ipSecurityRestrictions":[],"ipSecurityRestrictionsDefaultAction":"Deny","scmIpSecurityRestrictions":[{"name":"temp-deployer-scm","ipAddress":f"{sys.argv[2]}/32","action":"Allow","priority":90}],"scmIpSecurityRestrictionsDefaultAction":"Deny","scmIpSecurityRestrictionsUseMain":False}}}, open(sys.argv[3],"w"))' "$LOCATION" "$CIP" "$OB"
  az rest --method patch --url "https://management.azure.com${LOGIC_ARM_ID}?api-version=2023-12-01" --body "@$OB" -o none
  rm -f "$OB"
  TEMP_SCM_OPENED=1
  for _ in $(seq 1 15); do
    TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
    [ "$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $TOK" "https://${LOGIC_APP_NAME}.scm.azurewebsites.net/api/deployments" || echo "000")" = "200" ] && break
    sleep 6
  done
fi

TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
curl -4 -fsS -X POST -H "Authorization: Bearer $TOK" -H "Content-Type: application/octet-stream" --data-binary "@$WF_ZIP" "https://${LOGIC_APP_NAME}.scm.azurewebsites.net/api/zipdeploy" >/dev/null
echo "Shared Mail Logic App deployed: $LOGIC_APP_NAME (Managed ID principalId=$PRINCIPAL_ID)"
