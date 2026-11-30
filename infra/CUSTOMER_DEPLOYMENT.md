# Customer Deployment (KT & Enterprise App Service)

[English overview](../README.md#deployment) | [한국어 개요](../README.ko.md#배포)

AzBrief Enterprise deploys onto **existing shared platform infrastructure** as an Azure App Service
Linux Python web app (`PYTHON|3.12`) with an integrated triggered WebJob (`azbrief-digest-dispatcher`).
There is no Container Apps Environment, no container registry for the control plane, and no
Azure Communication Services dependency.

## Shared Platform Prerequisites (Customer-Owned)

Before running `scripts/deploy_appservice.ps1`, confirm the platform/network administrator has
prepared:

| Prerequisite | Requirement |
|---|---|
| **Shared App Service Plan** | Existing Linux App Service Plan (`Basic`, `Standard`, `PremiumV3/V4`, or `IsolatedV2`) in the deployment region (`reserved=true`). Must support Always On and regional VNet Integration. |
| **Outbound VNet Integration Subnet** | Pre-created subnet (`virtualNetworkSubnetResourceId`) delegated to `Microsoft.Web/serverFarms`. `routeAllOutboundTraffic=true` (`vnetRouteAllEnabled: true`) routes both Private Endpoint traffic and internet outbound through this VNet. |
| **Inbound Selected VNet Subnets & IPs** | `inboundAccessMode = "SelectedNetworks"` sets `publicNetworkAccess = "Enabled"` and `ipSecurityRestrictionsDefaultAction = "Deny"`. Each subnet in `allowedSubnetResourceIds` must have the `Microsoft.Web` service endpoint enabled (and must be distinct from the outbound integration subnet). Approved operator/proxy CIDRs go into `allowedIpRanges`. |
| **Shared Storage Account** | Private Blob Storage (`publicNetworkAccess: Disabled`) with a Blob Private Endpoint and VNet-linked `privatelink.blob.core.windows.net` Private DNS zone. Bicep creates only the single private `azbrief` container (`state/*` and `entries/*`) and grants container-scoped `Storage Blob Data Contributor`. |
| **Shared Key Vault** | Azure RBAC-enabled Key Vault (`enableRbacAuthorization: true`) with Private Endpoint and `privatelink.vaultcore.azure.net` Private DNS zone. Secrets (`API_KEY`, optional Entra secret) are written via ARM management plane and consumed via Key Vault references. |
| **Microsoft Foundry** | Foundry account and project (`foundryAccountResourceId`, `foundryProjectName`) reachable over its Private Endpoint / approved route. |

> Never create, resize, or mutate customer VNets, subnet delegations, service endpoints, or Private DNS
> links inside AzBrief templates. `scripts/preflight_appservice.py --live` verifies all prerequisites
> read-only and blocks before ARM writes when any contract is unmet.

## Deployment Procedure

### 1. Prepare Clean Deployment Workspace

From an approved deployment host with line of sight to ARM, SCM (`*.scm.azurewebsites.net`), and Foundry:

```powershell
git clone --branch '<reviewed-release-tag>' https://github.com/Networkdog/AzBriefEnterprise.git
Set-Location AzBriefEnterprise
python -m venv .venv
& .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -e ".[dev]"
az login --tenant '<customer-tenant-id>'
az account set --subscription '<customer-subscription-id>'
azd auth login --tenant-id '<customer-tenant-id>'
```

Copy `infra/appservice/main.parameters.example.json` to `infra/appservice/main.parameters.json`
(gitignored) and populate exact ARM resource IDs, `virtualNetworkSubnetResourceId`,
`allowedSubnetResourceIds`, `allowedIpRanges`, and configuration mode (`adminConfigurationSource`:
`managed` for console-editable Blob config, or `environment` for immutable ARM-owned settings).

### 2. Read-Only Preflight & ARM What-If

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.preflight_appservice --parameters-file ./infra/appservice/main.parameters.json --live
pwsh -File ./scripts/deploy_appservice.ps1 -ResourceGroup '<rg>' `
    -ParametersFile ./infra/appservice/main.parameters.json -WhatIfOnly
```

### 3. Deploy Foundry Prompt Agents & Hosted Agent

Provision the five specialist Prompt Agents and publish the Hosted Agent (`azure.yaml`):

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.provision_foundry_agents
python -m scripts.provision_foundry_agents --check
pwsh -File ./scripts/deploy_hosted_agent.ps1 -Environment '<azd-env>'
```

Grant the **Hosted Agent instance identity** (`azd ai agent show azbrief-analysis-hosted --output json` →
`instance_identity.principal_id`) `Azure AI User` on the Foundry account plus `Reader` on target
subscriptions (and `Billing Reader` at billing scope if commercial hierarchy tools are required).
Do **not** grant tenant evidence roles to the App Service control-plane UAMI.

### 4. Deploy App Service Control Plane & Triggered WebJob

```powershell
pwsh -File ./scripts/deploy_appservice.ps1 -ResourceGroup '<rg>' `
    -ParametersFile ./infra/appservice/main.parameters.json
```

`deploy_appservice.ps1` deploys `infra/appservice/main.bicep`, vendors Linux `cp312` wheels into
`.python_packages/lib/site-packages` (`SCM_DO_BUILD_DURING_DEPLOYMENT=false`), packages
`App_Data/jobs/triggered/azbrief-digest-dispatcher` with LF endings and `0755` permissions, deploys
the ZIP via Kudu, and verifies:

- VNet Integration (`virtualNetworkSubnetId`, `vnetRouteAllEnabled=true`) and `ipSecurityRestrictionsDefaultAction=Deny`
- `GET /health` → HTTP 200 (`healthy`)
- Triggered WebJob `azbrief-digest-dispatcher` registered with schedule `0 */5 * * * *`
- `/api/analyze` protected by `X-API-Key` (excluded from Easy Auth login redirect)
- `/admin` and `/archive` protected by Entra Easy Auth (`RedirectToLoginPage`) or returning 404 when disabled

### 5. Operational Acceptance Checklist

1. Confirm unauthorized networks/IPs receive `403 Ip Forbidden` while approved Selected VNet/IP callers reach `/health`.
2. Verify Key Vault references (`API_KEY`, optional Entra client secret) show `Resolved` in App Service Configuration.
3. Run one bounded analysis (via `/admin` with email off or `POST /api/analyze`), confirm `archived=1` under `entries/` in the `azbrief` container, and verify the scheduled checkpoint did not advance.
4. When mail is enabled, grant Microsoft Graph `Mail.Send` (Application) to the web app's User-Assigned Managed Identity (`identityPrincipalId`), redeploy with `enableMail=true` and `emailSenderAddress`, and verify inbox delivery to an approved test recipient.
