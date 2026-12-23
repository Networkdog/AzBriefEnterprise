---
name: kt-private-deployment
description: 'Prepare, review, and troubleshoot AzBrief deployments in the KT private Azure environment on Azure App Service. Use when: KT deployment, KT private network, shared App Service Plan, VNet Integration, vnetRouteAllEnabled, SelectedNetworks, Selected VNet and IP, ipSecurityRestrictions, Microsoft.Web service endpoint, Private Endpoint, Private DNS, WebJob scheduler, preflight_appservice.'
---

# KT Private Deployment (App Service + VNet Integration + WebJob)

This is a GitHub Copilot developer skill, not a Foundry Agent runtime instruction.
Use it whenever preparing, reviewing, or troubleshooting AzBrief Enterprise infrastructure and
deployments for the KT private Azure environment.

## Architecture & Sources of Truth

AzBrief Enterprise deploys **only** onto Azure App Service (never Container Apps):

- **Main control-plane template**: [`infra/appservice/main.bicep`](../../../infra/appservice/main.bicep) and pre-compiled [`infra/appservice/azuredeploy.json`](../../../infra/appservice/azuredeploy.json) / [`infra/appservice/main.json`](../../../infra/appservice/main.json)
- **KT single-archive customer kit & zero-flag deployer**: [`infra/appservice/Build-Package.ps1`](../../../infra/appservice/Build-Package.ps1), [`infra/appservice/Deploy-AppService.ps1`](../../../infra/appservice/Deploy-AppService.ps1), [`infra/appservice/deploy-appservice.sh`](../../../infra/appservice/deploy-appservice.sh), [`infra/appservice/deploy.config.example.json`](../../../infra/appservice/deploy.config.example.json), [`infra/appservice/CUSTOMER_DEPLOY_KO.md`](../../../infra/appservice/CUSTOMER_DEPLOY_KO.md)
- **Shared multi-tool Logic App Standard mail relay**: [`logicapp/README.md`](../../../logicapp/README.md), [`logicapp/send-mail/workflow.json`](../../../logicapp/send-mail/workflow.json), [`logicapp/infra/main.bicep`](../../../logicapp/infra/main.bicep), [`logicapp/infra/Deploy-MailLogicApp.ps1`](../../../logicapp/infra/Deploy-MailLogicApp.ps1)
- **Dev/POC shared-foundation bootstrapper**: [`infra/appservice/platform.bicep`](../../../infra/appservice/platform.bicep) and [`scripts/provision_appservice_platform.ps1`](../../../scripts/provision_appservice_platform.ps1)
- **Read-only preflight validator**: [`scripts/preflight_appservice.py`](../../../scripts/preflight_appservice.py)
- **Deterministic Linux-wheel & WebJob packager**: [`scripts/package_appservice.py`](../../../scripts/package_appservice.py)
- **One-shot deployment script**: [`scripts/deploy_appservice.ps1`](../../../scripts/deploy_appservice.ps1)
- **Operator & firewall guides**: [`infra/CUSTOMER_DEPLOYMENT.md`](../../../infra/CUSTOMER_DEPLOYMENT.md), [`infra/NETWORK_REQUIREMENTS.md`](../../../infra/NETWORK_REQUIREMENTS.md)
- **Contract tests**: [`tests/test_appservice_deployment.py`](../../../tests/test_appservice_deployment.py), [`tests/test_kt_password_and_storage_readiness.py`](../../../tests/test_kt_password_and_storage_readiness.py)

Never hand-edit `infra/appservice/azuredeploy.json` or `infra/appservice/main.json`; compile them from `infra/appservice/main.bicep`.

## Non-Negotiable KT Contract

| Area | Required Behavior |
|---|---|
| **Shared Platform Resources & Dedicated Key Vault** | Reuse shared infrastructure first (`asp-az01-stg-cloudwiz-msp-web-01` + `staz01stgcloudwizmsp01` for Web/API apps; `asp-az01-stg-cloudwiz-msp-logic-01` + `staz01stgcloudwizmsprt01` for Logic App Standard; `law-az01-stg-cloudwiz-msp`; shared Foundry `aif-az01-stg-cloudwiz-msp-01` with AzBrief child project `proj-az01-stg-cloudwiz-msp-azbrief-01`, auto-created idempotently and provisioned via `scripts/deploy_kt_foundry.ps1`). Direct Microsoft Graph `sendMail` (`enableMail: true`, `mailLogicAppSecretName: ""`) and default built-in auth (`admin` / `password`, salted `ADMIN_PASSWORD_HASH`) require **zero Key Vault**. **Never use the shared hosting Key Vault (`kv-az01-stg-cloudwiz-msp`)** — when Key Vault secrets are needed (`useKeyVaultSecret: true` or non-empty `mailLogicAppSecretName`), provision a **dedicated Key Vault + `pe-vault-*`** inside the dedicated per-app RG (`rg-...-msp-azbrief-01`). Isolate per-app resources (Web App, Logic App, UAMI `umi-az01-stg-cloudwiz-msp-*`, `pe-sites-*`, dedicated Key Vault) into dedicated per-app RGs (`rg-...-msp-azbrief-01`, `rg-...-msp-mail-01`), never `*-common-01` / `*-network-01` / `*-ai-01`. Zero VMs, zero Container PaaS/Docker, and zero Database services. |
| **Inbound Access & `sub-az01-og084902-stg-cloudwiz` Boundary** | Execute all App Service configuration mutations with `publicNetworkAccess = 'Disabled'`, then restore `Select Virtual Network and IP Addresses` (`publicNetworkAccess = 'Enabled'`, `DefaultAction = 'Deny'`, KT Cloud outbound IPs `211.47.20.25/32`, `211.47.20.26/32` + preserved IP/VNet rules) plus `pe-sites-*`. Adding allowed IPs (`allowedIpCidrs` or temporary `kudu_temp_scm_ip` `/32` SCM unlock via `az rest --method patch`) is **strictly limited to `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`)**. |
| **VNet Integration & Outbound** | Connect `virtualNetworkSubnetId` to the pre-created subnet delegated to `Microsoft.Web/serverFarms`. Keep `routeAllOutboundTraffic = true` (`vnetRouteAllEnabled: true`) so **both** Private Endpoint calls (Blob Storage, Key Vault, Foundry) and internet egress (Azure Update RSS, Microsoft Learn) traverse the integrated VNet route/firewall/DNS. Optional `customDnsServers` configures custom DNS forwarders. |
| **Inbound Access (Selected VNet + IP)** | Default `inboundAccessMode = 'SelectedNetworks'` sets `publicNetworkAccess: 'Enabled'` and `ipSecurityRestrictionsDefaultAction: 'Deny'`. Populate `allowedSubnetResourceIds` (`vnetSubnetResourceId` rules — client subnets must already have `Microsoft.Web` service endpoint enabled and must not equal the outbound integration subnet) and `allowedIpRanges` (`ipAddress` CIDR rules; `0.0.0.0/0` is rejected). Keep `scmUseMainIpRestrictions = true` unless dedicated approved `scmAllowedSubnetResourceIds`/`scmAllowedIpRanges` are supplied. |
| **Scheduled Digest via WebJob** | No Container Apps Job, Function App, or Automation Runbook. Scheduling runs as a singleton triggered WebJob (`App_Data/jobs/triggered/azbrief-digest-dispatcher`, `0 */5 * * * *`) inside the same Linux site (`alwaysOn: true`, `WEBSITE_SKIP_RUNNING_KUDUAGENT: 'false'`, `SCM_DO_BUILD_DURING_DEPLOYMENT: 'false'`). |
| **Packaging & KuduSync Safety** | Vendored Linux `cp312` wheels live in `.python_packages/lib/site-packages`, which MUST appear **before** `$PYTHONPATH` in `startup.sh` and `run.sh` so pre-installed Oryx packages never collide with vendored C extensions (`pydantic_core`). Zip entry timestamps are derived deterministically from each file's SHA-256 (`_content_date_time`) so KuduSync never skips same-byte-length updates. `.sh` scripts always carry LF endings and Unix mode `0755`. |
| **Secrets & Least Privilege** | `keyVaultReferenceIdentity` resolves `API_KEY` and `MICROSOFT_PROVIDER_AUTHENTICATION_SECRET` from Key Vault (`Key Vault Secrets User` only). Key Vault secrets are written via ARM management plane only when non-empty. Blob `Storage Blob Data Contributor` is scoped strictly to the single `azbrief` container (`state/*` and `entries/*`), never the whole Storage Account. |
| **Restricted Identity / Environment Config** | When KT policy prohibits console Blob mutations or Entra browser SSO, set `adminConfigurationSource = 'environment'` (`ADMIN_CONFIGURATION_SOURCE=environment`, validated `AUTOMATIC_RUN_TIMES_UTC` JSON array, validated `SUBSCRIBERS` JSON array) and leave `adminEntraClientId` empty so `/admin` and `/archive` fail closed (`404`) while `/api/analyze` and the WebJob run normally with ETag-protected `automatic-run-state.json`. |
| **Distinct Identities** | Keep App Service UAMI (control plane: Key Vault secrets, `azbrief` container, Foundry User to invoke Hosted Agent, Microsoft Graph `Mail.Send`) and Hosted Agent instance MI (`Azure AI User` + subscription `Reader` / optional `Billing Reader`) strictly separate. |

## Preflight & Troubleshooting Rules

1. **Always run `preflight_appservice.py` before deployment**:
   ```powershell
   & .\.venv\Scripts\Activate.ps1
   python -m scripts.preflight_appservice --parameters-file infra\appservice\main.parameters.json --live
   ```
   It blocks missing `Microsoft.Web/serverFarms` delegation on the integration subnet, missing `Microsoft.Web` service endpoints on `allowedSubnetResourceIds`, `0.0.0.0/0` rules in `SelectedNetworks`, Windows/Free/Shared App Service Plans, region mismatches, and non-RBAC Key Vaults.
2. **Async Zip Deploy Tracking**: Always pass `--async true --track-status false` to `az webapp deploy` and poll ARM `/deployments?api-version=2023-12-01` (`status == 4` Succeeded, `3` Failed) so CLI tracking never hangs on SCM front-end timeouts.
3. **Key Vault / Storage 403 despite RBAC**: Verify `vnetRouteAllEnabled: true`, confirm the VNet links `privatelink.blob.core.windows.net` and `privatelink.vaultcore.azure.net` without duplicate overlapping zones, and check `customDnsServers` if the VNet uses a custom DNS proxy.

## Validation Checklist

```powershell
& .\.venv\Scripts\Activate.ps1
az bicep build --file infra\appservice\main.bicep --outfile infra\appservice\azuredeploy.json
Copy-Item infra\appservice\azuredeploy.json infra\appservice\main.json -Force
az bicep build --file logicapp\infra\main.bicep --outfile logicapp\infra\azuredeploy.json
az bicep build --file infra\appservice\platform.bicep --stdout > $null
python "$HOME\.agents\skills\kt-stg-cloudwiz-deploy-kit\scripts\validate-kt-deploy-kit.py" --infra-dir infra\appservice --kit-zip artifacts\appservice\azbrief-customer-kit.zip
python -m pytest tests\test_appservice_deployment.py tests\test_kt_password_and_storage_readiness.py tests\test_architecture_boundaries.py -o "addopts=" -q
python -c "import src, src.main, src.scheduler, src.hosted_agent"
```
