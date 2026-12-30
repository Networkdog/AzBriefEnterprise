#!/usr/bin/env bash
# KT Shared Multi-Tool Email Relay ('logic-az01-stg-cloudwiz-msp-sendbot-01') Bash Deployment Script.
set -euo pipefail

# The bash 3.2 of macOS has no lowercase expansion.
lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_HELPER=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then PY_HELPER="$cand"; break; fi
done
if [ -z "$PY_HELPER" ]; then
  echo "[ERROR] python3 is required by deploy-mail-logicapp.sh (or run pwsh ./Deploy-MailLogicApp.ps1 which needs no Python)." >&2
  exit 1
fi

CONFIG_FILE=""
SUBSCRIPTION_ID="85917d52-02ad-493b-a2f7-d6180b0750aa"
RESOURCE_GROUP="rg-az01-og084902-stg-cloudwiz-msp-common-01"
LOCATION="koreacentral"
LOGIC_APP_NAME="logic-az01-stg-cloudwiz-msp-sendbot-01"
WORKFLOW_PLAN_NAME="asp-az01-stg-cloudwiz-msp-logic-01"
WORKFLOW_PLAN_SKU="WS1"
EXISTING_PLAN_ID="/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Web/serverfarms/asp-az01-stg-cloudwiz-msp-logic-01"
MANAGED_IDENTITY_NAME="umi-az01-stg-cloudwiz-msp-sendbot-01"
STORAGE_ACCOUNT="/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Storage/storageAccounts/staz01stgcloudwizmsprt01"
KEY_VAULT=""
SECRET_NAME="shared-mail-relay-callback-url"
LAW_ID="/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.OperationalInsights/workspaces/law-az01-stg-cloudwiz-msp"
PUBLIC_ACCESS="Enabled"
ALLOWED_IPS_JSON='["211.47.20.25/32","211.47.20.26/32"]'
VNET_SUBNET_ID=""
VNET_SUBNET_NAME=""
VNET_SUBNET_PREFIX=""
VNET_ROUTE_ALL="false"
PE_SUBNET_ID="/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-network-01/providers/Microsoft.Network/virtualNetworks/vnet-az01-og084902-cloudwiz-msp-01/subnets/sbn-az01-og084902-cloudwiz-msp-pe"
ENABLE_PE="true"
MAIL_ALLOWED_SENDERS="*"
MAIL_DEFAULT_SENDER=""
MAIL_ALLOWED_CALLERS=""
MAIL_ACS_ENDPOINT=""
CALLER_ENTRA_CLIENT_ID=""
TAGS_JSON='{"Application":"sendbot","Environment":"stg","Service":"OG084902","ServiceGrade":"C"}'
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

EXPLICIT_EX_PLAN=0
if [ -z "$CONFIG_FILE" ]; then
  if [ -f "$HERE/deploy.mail-logicapp.json" ]; then
    CONFIG_FILE="$HERE/deploy.mail-logicapp.json"
  elif [ -f "$HERE/deploy.mail-logicapp.example.json" ]; then
    CONFIG_FILE="$HERE/deploy.mail-logicapp.example.json"
  fi
fi

if [ -n "$CONFIG_FILE" ]; then
  eval "$("$PY_HELPER" - "$CONFIG_FILE" <<'PY'
import json, re, shlex, sys
raw = [ln for ln in open(sys.argv[1], encoding="utf-8").splitlines() if not re.match(r"^\s*//", ln)]
cfg = json.loads("\n".join(raw))
s = lambda k, d="": str(cfg.get(k, d) if cfg.get(k) is not None else d)
for k, prop in {
    "CFG_SUB": "subscriptionId",
    "CFG_RG": "resourceGroup",
    "CFG_LOC": "location",
    "CFG_NAME": "logicAppName",
    "CFG_PLAN": "workflowPlanName",
    "CFG_SKU": "workflowPlanSku",
    "CFG_EX_PLAN": "existingWorkflowPlanId",
    "CFG_MI": "managedIdentityName",
    "CFG_ST": "storageAccount",
    "CFG_KV": "keyVault",
    "CFG_SEC": "callbackUrlKeyVaultSecretName",
    "CFG_LAW": "logAnalyticsWorkspace",
    "CFG_PNA": "logicAppPublicNetworkAccess",
    "CFG_VNET": "vnetIntegrationSubnetId",
    "CFG_VNET_NAME": "vnetIntegrationSubnetName",
    "CFG_VNET_PFX": "vnetIntegrationSubnetPrefix",
    "CFG_PE": "privateEndpointSubnetId",
    "CFG_SENDERS": "mailAllowedSenders",
    "CFG_DEF_SENDER": "mailDefaultSender",
    "CFG_CALLERS": "mailAllowedCallers",
    "CFG_ACS": "mailAcsEndpoint",
    "CFG_ENTRA": "callerEntraClientId",
}.items():
    print(f"HAS_{k}={'1' if prop in cfg and cfg[prop] is not None else '0'}")
    print(f"{k}={shlex.quote(s(prop))}")
if "allowedIpCidrs" in cfg and isinstance(cfg["allowedIpCidrs"], list):
    print(f"ALLOWED_IPS_JSON={shlex.quote(json.dumps([str(x) for x in cfg['allowedIpCidrs'] if x]))}")
if "enableLogicAppPrivateEndpoint" in cfg and cfg["enableLogicAppPrivateEndpoint"] is not None:
    print(f"ENABLE_PE={'true' if cfg['enableLogicAppPrivateEndpoint'] else 'false'}")
if "vnetRouteAllEnabled" in cfg and cfg["vnetRouteAllEnabled"] is not None:
    print(f"VNET_ROUTE_ALL={'true' if cfg['vnetRouteAllEnabled'] else 'false'}")
if "tags" in cfg and isinstance(cfg["tags"], dict):
    print(f"TAGS_JSON={shlex.quote(json.dumps({str(k): str(v) for k, v in cfg['tags'].items() if not str(k).startswith('_')}))}")
PY
)"
  [ -n "$CFG_SUB" ] && SUBSCRIPTION_ID="$CFG_SUB"
  [ -n "$CFG_RG" ] && RESOURCE_GROUP="$CFG_RG"
  [ -n "$CFG_LOC" ] && LOCATION="$CFG_LOC"
  [ -n "$CFG_NAME" ] && LOGIC_APP_NAME="$CFG_NAME"
  [ -n "$CFG_PLAN" ] && WORKFLOW_PLAN_NAME="$CFG_PLAN"
  [ -n "$CFG_SKU" ] && WORKFLOW_PLAN_SKU="$CFG_SKU"
  if [ "$HAS_CFG_EX_PLAN" = "1" ]; then EXISTING_PLAN_ID="$CFG_EX_PLAN"; EXPLICIT_EX_PLAN=1; fi
  [ -n "$CFG_MI" ] && MANAGED_IDENTITY_NAME="$CFG_MI"
  [ "$HAS_CFG_ST" = "1" ] && STORAGE_ACCOUNT="$CFG_ST"
  [ "$HAS_CFG_KV" = "1" ] && KEY_VAULT="$CFG_KV"
  [ "$HAS_CFG_SEC" = "1" ] && SECRET_NAME="$CFG_SEC"
  [ "$HAS_CFG_LAW" = "1" ] && LAW_ID="$CFG_LAW"
  [ -n "$CFG_PNA" ] && PUBLIC_ACCESS="$CFG_PNA"
  [ "$HAS_CFG_VNET" = "1" ] && VNET_SUBNET_ID="$CFG_VNET"
  [ "$HAS_CFG_VNET_NAME" = "1" ] && VNET_SUBNET_NAME="$CFG_VNET_NAME"
  [ "$HAS_CFG_VNET_PFX" = "1" ] && VNET_SUBNET_PREFIX="$CFG_VNET_PFX"
  [ "$HAS_CFG_PE" = "1" ] && PE_SUBNET_ID="$CFG_PE"
  [ "$HAS_CFG_SENDERS" = "1" ] && MAIL_ALLOWED_SENDERS="$CFG_SENDERS"
  [ "$HAS_CFG_DEF_SENDER" = "1" ] && MAIL_DEFAULT_SENDER="$CFG_DEF_SENDER"
  [ "$HAS_CFG_CALLERS" = "1" ] && MAIL_ALLOWED_CALLERS="$CFG_CALLERS"
  [ "$HAS_CFG_ACS" = "1" ] && MAIL_ACS_ENDPOINT="$CFG_ACS"
  [ "$HAS_CFG_ENTRA" = "1" ] && CALLER_ENTRA_CLIENT_ID="$CFG_ENTRA"
fi

[ -n "$SUBSCRIPTION_ID" ] && az account set --subscription "$SUBSCRIPTION_ID"
CURRENT_SUB="$(az account show --query id -o tsv | tr -d '\r')"
TENANT_ID="$(az account show --query tenantId -o tsv | tr -d '\r')"
KT_TENANT_ID="e6c9ec09-8430-4a99-bf15-242bc089b409"
KT_STG_CLOUDWIZ_SUB_ID="85917d52-02ad-493b-a2f7-d6180b0750aa"
ALLOW_IP_RULES=0
if [ "$(lower "$CURRENT_SUB")" = "$KT_STG_CLOUDWIZ_SUB_ID" ] || [ "$(lower "$TENANT_ID")" != "$KT_TENANT_ID" ]; then
  ALLOW_IP_RULES=1
fi

if [[ "$(lower "$RESOURCE_GROUP")" =~ -(network|ai)-[0-9]+$ ]]; then
  echo "[ERROR] Shared Mail Logic App must be placed in 'rg-az01-og084902-stg-cloudwiz-msp-common-01' (got '$RESOURCE_GROUP')." >&2
  exit 1
fi
if [[ "$(lower "$STORAGE_ACCOUNT")" == *"/staz01stgcloudwizmsp01" ]]; then
  echo "[ERROR] staz01stgcloudwizmsp01 is reserved for general app data; use Logic App runtime storage 'staz01stgcloudwizmsprt01'." >&2
  exit 1
fi
if [ -n "$KEY_VAULT" ] && { [[ "$(lower "$KEY_VAULT")" =~ (^|/)kv-az01-stg-cloudwiz-msp$ ]] || [[ "$(lower "$KEY_VAULT")" =~ /resourcegroups/[^/]*-(common|network|ai)-[0-9]+/providers/microsoft\.keyvault/vaults/ ]]; }; then
  echo "[ERROR] Shared hosting Key Vault ('kv-az01-stg-cloudwiz-msp') must NOT be used. Specify a dedicated Key Vault ARM ID or leave keyVault empty." >&2
  exit 1
fi
if [ "$PUBLIC_ACCESS" != "Disabled" ] && [ "$ALLOW_IP_RULES" -eq 0 ]; then
  echo "[ERROR] Enabling publicNetworkAccess is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($KT_STG_CLOUDWIZ_SUB_ID)." >&2
  exit 1
fi

RG_EXISTS="$(az group exists -n "$RESOURCE_GROUP" 2>/dev/null | tr -d '\r' || echo "false")"
if [ "$RG_EXISTS" != "true" ] && [ "$WHAT_IF_ONLY" -eq 0 ]; then
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --tags "Application=sendbot" "HostingPlatform=logic-app-standard" -o none
  RG_EXISTS="true"
fi

IS_WORKFLOW_STANDARD="true"
if [ -n "$EXISTING_PLAN_ID" ] && [ "$EXPLICIT_EX_PLAN" -eq 0 ] && [[ "$(lower "$EXISTING_PLAN_ID")" != "/subscriptions/$(lower "$CURRENT_SUB")/"* ]]; then
  EXISTING_PLAN_ID=""
fi
if [ -n "$EXISTING_PLAN_ID" ]; then
  WORKFLOW_PLAN_NAME="${EXISTING_PLAN_ID##*/}"
  if plan_json="$(az resource show --ids "$EXISTING_PLAN_ID" --api-version 2023-12-01 -o json 2>/dev/null)"; then
    PLAN_RESERVED="$(printf '%s' "$plan_json" | "$PY_HELPER" -c 'import json,sys; d=json.load(sys.stdin); print(str(d.get("properties",{}).get("reserved",False)).lower())')"
    PLAN_SITES="$(printf '%s' "$plan_json" | "$PY_HELPER" -c 'import json,sys; d=json.load(sys.stdin); print(int(d.get("properties",{}).get("numberOfSites",0) or 0))')"
    PLAN_TIER="$(printf '%s' "$plan_json" | "$PY_HELPER" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("sku",{}).get("tier",""))')"
    if [ -z "$VNET_SUBNET_ID" ]; then
      VNET_SUBNET_ID="$(az rest --method get --url "https://management.azure.com${EXISTING_PLAN_ID}/virtualNetworkConnections?api-version=2023-12-01" -o json 2>/dev/null | "$PY_HELPER" -c 'import json,sys
try:
 d=json.load(sys.stdin); items=d.get("value",d if isinstance(d,list) else [])
 print(next((x["properties"]["vnetResourceId"] for x in items if isinstance(x,dict) and x.get("properties",{}).get("vnetResourceId")), ""))
except Exception: print("")' || true)"
    fi
    if [ "$PLAN_RESERVED" = "true" ]; then
      if [ "$PLAN_SITES" -gt 0 ]; then
        echo "[ERROR] Plan '$WORKFLOW_PLAN_NAME' is a Linux plan (reserved=true) with $PLAN_SITES site(s); Logic App Standard requires WorkflowStandard or Windows." >&2
        exit 1
      fi
      if [ "$WHAT_IF_ONLY" -eq 0 ]; then
        az rest --method delete --url "https://management.azure.com${EXISTING_PLAN_ID}?api-version=2023-12-01" -o none
        for _ in $(seq 1 36); do
          az resource show --ids "$EXISTING_PLAN_ID" --api-version 2023-12-01 -o none >/dev/null 2>&1 || break
          sleep 5
        done
      fi
      EXISTING_PLAN_ID=""
    else
      [ "$(lower "$PLAN_TIER")" != "workflowstandard" ] && IS_WORKFLOW_STANDARD="false"
    fi
  else
    EXISTING_PLAN_ID=""
  fi
fi

if [ -z "$VNET_SUBNET_ID" ] && [ -n "$PE_SUBNET_ID" ]; then
  PE_VNET_ID="${PE_SUBNET_ID%/subnets/*}"
  if vnet_json="$(az network vnet show --ids "$PE_VNET_ID" -o json 2>/dev/null)"; then
    eval "$(printf '%s' "$vnet_json" | "$PY_HELPER" - "$VNET_SUBNET_NAME" "$VNET_SUBNET_PREFIX" <<'PY'
import ipaddress, json, shlex, sys
vnet = json.load(sys.stdin)
req_name, req_pfx = sys.argv[1], sys.argv[2]
subs = vnet.get("subnets", [])
found_id = ""
if req_name:
    for s in subs:
        if s.get("name", "").lower() == req_name.lower():
            found_id = s.get("id", "")
            break
else:
    for s in subs:
        nm = s.get("name", "")
        dels = [d.get("serviceName", "").lower() for d in (s.get("delegations") or [])]
        sals = s.get("serviceAssociationLinks") or []
        ips = s.get("ipConfigurations") or []
        if not nm.lower().endswith("pe") and "microsoft.web/serverfarms" in dels and not sals and not ips:
            found_id = s.get("id", "")
            break
free_cidr = req_pfx
if not found_id and not free_cidr:
    used = []
    for s in subs:
        for p in ([s.get("addressPrefix")] if s.get("addressPrefix") else []) + (s.get("addressPrefixes") or []):
            try: used.append(ipaddress.ip_network(p, strict=False))
            except Exception: pass
    for sp in (vnet.get("addressSpace", {}).get("addressPrefixes") or []):
        try:
            net = ipaddress.ip_network(sp, strict=False)
            if net.prefixlen <= 27:
                for cand in net.subnets(new_prefix=27):
                    if not any(cand.overlaps(u) for u in used):
                        free_cidr = str(cand); break
        except Exception: pass
        if free_cidr: break
taken_names = {s.get("name", "").lower() for s in subs}
new_name = req_name or next((f"sbn-az01-og084902-cloudwiz-msp-logic-{i:02d}" for i in range(1, 10) if f"sbn-az01-og084902-cloudwiz-msp-logic-{i:02d}" not in taken_names), "sbn-az01-og084902-cloudwiz-msp-logic-01")
nsg_id = next((s["networkSecurityGroup"]["id"] for s in subs if not s.get("name","").lower().endswith("pe") and s.get("networkSecurityGroup",{}).get("id")), "")
print(f"FOUND_VNET_SUB_ID={shlex.quote(found_id)}")
print(f"NEW_VNET_SUB_NAME={shlex.quote(new_name)}")
print(f"NEW_VNET_SUB_CIDR={shlex.quote(free_cidr)}")
print(f"SIBLING_NSG_ID={shlex.quote(nsg_id)}")
PY
)"
    if [ -n "$FOUND_VNET_SUB_ID" ]; then
      VNET_SUBNET_ID="$FOUND_VNET_SUB_ID"
    elif [ -n "$NEW_VNET_SUB_CIDR" ] && [ "$WHAT_IF_ONLY" -eq 0 ]; then
      VNET_RG="$(printf '%s' "$PE_VNET_ID" | cut -d'/' -f5)"
      VNET_NM="${PE_VNET_ID##*/}"
      SUB_ARGS=(network vnet subnet create -g "$VNET_RG" --vnet-name "$VNET_NM" -n "$NEW_VNET_SUB_NAME" --address-prefixes "$NEW_VNET_SUB_CIDR" --delegations Microsoft.Web/serverFarms)
      [ -n "$SIBLING_NSG_ID" ] && SUB_ARGS+=(--network-security-group "$SIBLING_NSG_ID")
      VNET_SUBNET_ID="$(az "${SUB_ARGS[@]}" --query id -o tsv | tr -d '\r')"
    fi
  fi
fi

LOGIC_ARM_ID="/subscriptions/$CURRENT_SUB/resourceGroups/$RESOURCE_GROUP/providers/Microsoft.Web/sites/$LOGIC_APP_NAME"
DEPLOY_PE="$ENABLE_PE"
SITES_DNS_ZONE_ID=""

if existing_site_json="$(az resource show --ids "$LOGIC_ARM_ID" --api-version 2023-12-01 -o json 2>/dev/null)"; then
  HAS_APPROVED_PE="$(printf '%s' "$existing_site_json" | "$PY_HELPER" -c 'import json,sys; d=json.load(sys.stdin); conns=d.get("properties",{}).get("privateEndpointConnections") or []; print("1" if any((c.get("properties",{}).get("privateLinkServiceConnectionState",{}).get("status","").lower()=="approved") for c in conns) else "0")')"
  [ "$HAS_APPROVED_PE" = "1" ] && DEPLOY_PE="false"
  EXISTING_PNA="$(printf '%s' "$existing_site_json" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin).get("properties",{}).get("publicNetworkAccess","Disabled"))')"
else
  EXISTING_PNA=""
fi

if [ "$DEPLOY_PE" = "true" ] && [ -n "$PE_SUBNET_ID" ]; then
  TARGET_VNET_ID="${PE_SUBNET_ID%/subnets/*}"
  VNET_RG_DNS="$(printf '%s' "$TARGET_VNET_ID" | cut -d'/' -f5)"
  SITES_DNS_ZONE_ID="$(az network private-dns zone show -g "$VNET_RG_DNS" -n privatelink.azurewebsites.net --query id -o tsv 2>/dev/null | tr -d '\r' || true)"
fi

RG_TAGS_JSON="{}"
if [ "$RG_EXISTS" = "true" ]; then
  RG_TAGS_JSON="$(az group show -n "$RESOURCE_GROUP" --query tags -o json 2>/dev/null || echo "{}")"
fi

PARAM_FILE="$(mktemp)"
RESTORE_ACCESS_PENDING=0
restore_network_access() {
  local rb
  rb="$(mktemp)"
  "$PY_HELPER" - "$LOCATION" "$PUBLIC_ACCESS" "$ALLOWED_IPS_JSON" "$rb" <<'PY'
import json, sys
loc, pna, ips_raw, out_path = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
ips = [x if "/" in x else f"{x}/32" for x in json.loads(ips_raw)]
rules = [{"name": f"allow-client-{i+1}", "ipAddress": c, "action": "Allow", "priority": 100 + i*10} for i, c in enumerate(ips)]
def_act = "Deny" if (pna == "Disabled" or rules) else "Allow"
body = {
    "location": loc,
    "properties": {
        "publicNetworkAccess": pna,
        "siteConfig": {
            "publicNetworkAccess": pna,
            "ipSecurityRestrictions": rules,
            "ipSecurityRestrictionsDefaultAction": def_act,
            "scmIpSecurityRestrictions": rules,
            "scmIpSecurityRestrictionsDefaultAction": def_act,
            "scmIpSecurityRestrictionsUseMain": False,
        },
    },
}
json.dump(body, open(out_path, "w", encoding="utf-8"))
PY
  az rest --method patch --url "https://management.azure.com${LOGIC_ARM_ID}?api-version=2023-12-01" --body "@$rb" -o none >/dev/null 2>&1 || true
  rm -f "$rb"
}

cleanup() {
  rm -f "$PARAM_FILE" "${TEMP_WF_ZIP:-}"
  if [ "$RESTORE_ACCESS_PENDING" -eq 1 ]; then
    restore_network_access
  fi
}
trap cleanup EXIT

"$PY_HELPER" - "$PARAM_FILE" "$LOCATION" "$LOGIC_APP_NAME" "$WORKFLOW_PLAN_NAME" "$WORKFLOW_PLAN_SKU" "$EXISTING_PLAN_ID" "$IS_WORKFLOW_STANDARD" "$MANAGED_IDENTITY_NAME" "$STORAGE_ACCOUNT" "$LAW_ID" "$ALLOWED_IPS_JSON" "$VNET_SUBNET_ID" "$VNET_ROUTE_ALL" "$PE_SUBNET_ID" "$DEPLOY_PE" "$SITES_DNS_ZONE_ID" "$MAIL_ALLOWED_SENDERS" "$MAIL_DEFAULT_SENDER" "$MAIL_ALLOWED_CALLERS" "$MAIL_ACS_ENDPOINT" "$CALLER_ENTRA_CLIENT_ID" "$ASSIGN_RBAC" "$RG_TAGS_JSON" "$TAGS_JSON" <<'PY'
import json, sys
a = sys.argv[1:]
rg_tags = json.loads(a[22] or "{}") or {}
cfg_tags = json.loads(a[23] or "{}") or {}
merged_tags = {"Application": "sendbot", "HostingPlatform": "logic-app-standard"}
for k, v in rg_tags.items():
    if not str(k).startswith("hidden-"):
        merged_tags[str(k)] = str(v)
for k, v in cfg_tags.items():
    merged_tags[str(k)] = str(v)
if ("Service" in merged_tags or "ServiceGrade" in merged_tags or "Name" in merged_tags) and "Name" not in cfg_tags:
    merged_tags["Name"] = a[2]
params = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {
        "location": {"value": a[1]},
        "logicAppName": {"value": a[2]},
        "workflowPlanName": {"value": a[3]},
        "workflowPlanSku": {"value": a[4]},
        "existingWorkflowPlanId": {"value": a[5]},
        "isWorkflowStandardPlan": {"value": a[6] == "true"},
        "managedIdentityName": {"value": a[7]},
        "existingStorageAccountId": {"value": a[8]},
        "existingLogAnalyticsWorkspaceId": {"value": a[9]},
        "logicAppPublicNetworkAccess": {"value": "Disabled"},
        "allowedIpCidrs": {"value": json.loads(a[10])},
        "vnetIntegrationSubnetId": {"value": a[11]},
        "vnetRouteAllEnabled": {"value": a[12] == "true"},
        "privateEndpointSubnetId": {"value": a[13]},
        "enableLogicAppPrivateEndpoint": {"value": a[14] == "true"},
        "sitesPrivateDnsZoneId": {"value": a[15]},
        "mailAllowedSenders": {"value": a[16]},
        "mailDefaultSender": {"value": a[17]},
        "mailAllowedCallers": {"value": a[18]},
        "mailAcsEndpoint": {"value": a[19]},
        "callerEntraClientId": {"value": a[20]},
        "assignDataPlaneRbac": {"value": a[21] == "1"},
        "tags": {"value": merged_tags},
    },
}
json.dump(params, open(a[0], "w", encoding="utf-8"))
PY

TEMPLATE="$HERE/azuredeploy.json"
[ ! -f "$TEMPLATE" ] && TEMPLATE="$HERE/main.bicep"

az deployment group what-if -g "$RESOURCE_GROUP" --name "shared-mail-logicapp-preview" --template-file "$TEMPLATE" --parameters "@$PARAM_FILE"
[ "$WHAT_IF_ONLY" -eq 1 ] && exit 0

if [ -n "$EXISTING_PNA" ] && [ "$EXISTING_PNA" != "Disabled" ]; then
  RESTORE_ACCESS_PENDING=1
  DIS_FILE="$(mktemp)"
  "$PY_HELPER" -c 'import json,sys; json.dump({"location":sys.argv[1],"properties":{"publicNetworkAccess":"Disabled","siteConfig":{"publicNetworkAccess":"Disabled","ipSecurityRestrictionsDefaultAction":"Deny","scmIpSecurityRestrictionsDefaultAction":"Deny","scmIpSecurityRestrictionsUseMain":False}}}, open(sys.argv[2],"w"))' "$LOCATION" "$DIS_FILE"
  az rest --method patch --url "https://management.azure.com${LOGIC_ARM_ID}?api-version=2023-12-01" --body "@$DIS_FILE" -o none
  rm -f "$DIS_FILE"
elif [ "$PUBLIC_ACCESS" = "Enabled" ] && [ "$ALLOW_IP_RULES" -eq 1 ]; then
  RESTORE_ACCESS_PENDING=1
fi

OUT_JSON="$(az deployment group create -g "$RESOURCE_GROUP" --name "shared-mail-logicapp-$(date -u +%Y%m%d%H%M%S)" --template-file "$TEMPLATE" --parameters "@$PARAM_FILE" --query properties.outputs -o json)"
PRINCIPAL_ID="$(printf '%s' "$OUT_JSON" | "$PY_HELPER" -c 'import json,sys; print(json.load(sys.stdin)["principalId"]["value"])')"

WF_ZIP="$HERE/shared-mail-logicapp.zip"
TEMP_WF_ZIP=""
if [ ! -f "$WF_ZIP" ]; then
  TEMP_WF_ZIP="$(mktemp --suffix=.zip)"
  WF_ZIP="$TEMP_WF_ZIP"
  WF_ROOT="$HERE"
  [ -f "$HERE/../host.json" ] && WF_ROOT="$HERE/.."
  "$PY_HELPER" -c 'import pathlib,sys,time,zipfile; r=pathlib.Path(sys.argv[1]); z=zipfile.ZipFile(sys.argv[2],"w",zipfile.ZIP_DEFLATED); t=time.gmtime()[:6]; [z.writestr(zipfile.ZipInfo(p,t),(r/p).read_bytes()) for p in ("host.json","connections.json","send-mail/workflow.json")]; z.close()' "$WF_ROOT" "$WF_ZIP"
fi

if [ "$PUBLIC_ACCESS" = "Enabled" ] && [ "$ALLOW_IP_RULES" -eq 1 ]; then
  restore_network_access
  RESTORE_ACCESS_PENDING=0
fi

TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
CODE="$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $TOK" "https://${LOGIC_APP_NAME}.scm.azurewebsites.net/api/deployments" || echo "000")"
if [ "$CODE" != "200" ]; then
  if [ "$ALLOW_IP_RULES" -eq 0 ]; then
    echo "[ERROR] Cannot reach Kudu Private Endpoint for '$LOGIC_APP_NAME' from this network." >&2
    exit 1
  fi
  CIP="$(curl -4 -fsS https://api.ipify.org || curl -4 -fsS https://ifconfig.me/ip)"
  OB="$(mktemp)"
  "$PY_HELPER" - "$LOCATION" "$CIP" "$ALLOWED_IPS_JSON" "$OB" <<'PY'
import json, sys
loc, cip, ips_raw, out_p = sys.argv[1], sys.argv[2].strip(), sys.argv[3], sys.argv[4]
ips = [x if "/" in x else f"{x}/32" for x in json.loads(ips_raw)]
perm = [{"name": f"allow-client-{i+1}", "ipAddress": c, "action": "Allow", "priority": 100 + i*10} for i, c in enumerate(ips)]
scm = [{"name": "temp-deployer-scm-1", "ipAddress": f"{cip}/32", "action": "Allow", "priority": 80}] + perm
json.dump({"location": loc, "properties": {"publicNetworkAccess": "Enabled", "siteConfig": {"publicNetworkAccess": "Enabled", "ipSecurityRestrictions": perm, "ipSecurityRestrictionsDefaultAction": "Deny", "scmIpSecurityRestrictions": scm, "scmIpSecurityRestrictionsDefaultAction": "Deny", "scmIpSecurityRestrictionsUseMain": False}}}, open(out_p, "w", encoding="utf-8"))
PY
  az rest --method patch --url "https://management.azure.com${LOGIC_ARM_ID}?api-version=2023-12-01" --body "@$OB" -o none
  rm -f "$OB"
  RESTORE_ACCESS_PENDING=1
  for _ in $(seq 1 30); do
    TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
    [ "$(curl -4 -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $TOK" "https://${LOGIC_APP_NAME}.scm.azurewebsites.net/api/deployments" || echo "000")" = "200" ] && break
    sleep 6
  done
fi

TOK="$(az account get-access-token --resource https://management.azure.com --query accessToken -o tsv | tr -d '\r')"
curl -4 -fsS -X POST -H "Expect:" -H "Authorization: Bearer $TOK" -H "Content-Type: application/octet-stream" --data-binary "@$WF_ZIP" "https://${LOGIC_APP_NAME}.scm.azurewebsites.net/api/zipdeploy?isAsync=true" >/dev/null
sleep 5
restore_network_access
RESTORE_ACCESS_PENDING=0
az webapp restart -g "$RESOURCE_GROUP" -n "$LOGIC_APP_NAME" -o none || true
echo "Shared Mail Logic App & 'send-mail' workflow deployed: $LOGIC_APP_NAME in $RESOURCE_GROUP on $WORKFLOW_PLAN_NAME (Managed ID principalId=$PRINCIPAL_ID)"
