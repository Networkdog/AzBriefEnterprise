---
name: kt-private-deployment
description: 'Deploy AzBrief to the KT Azure environment and build the customer kit. Use when: KT, stg-cloudwiz, customer kit, CUSTOMER_DEPLOY_KO, Deploy-AppService, deploy.config.json, shared App Service Plan, Private Endpoint, VNet integration, public network access, allowed IP, Azure Policy, managed identity roles, Foundry User, run diagnostics, manual run fails.'
---

# KT deployment

[`infra/appservice/README.md`](../../../infra/appservice/README.md) describes files and scripts,
[`NETWORK_REQUIREMENTS.md`](../../../infra/NETWORK_REQUIREMENTS.md) the connections. The customer works with
[`CUSTOMER_DEPLOY_KO.md`](../../../infra/appservice/CUSTOMER_DEPLOY_KO.md) only.

## Environment

"KT Cloud 개발환경" means the subscription `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`).

| Resource | Use |
|---|---|
| `rg-az01-og084902-stg-cloudwiz-msp-azbrief-01` | Everything that belongs only to AzBrief |
| `asp-az01-stg-cloudwiz-msp-web-01` (`common-01`) | Shared Linux plan for web apps. `...-logic-01` is for Logic Apps only |
| `staz01stgcloudwizmsp01` (`common-01`) | Shared data storage, container `azbrief`. `staz01stgcloudwizmsprt01` is the runtime storage of Logic Apps: never use it |
| `law-az01-stg-cloudwiz-msp` (`common-01`) | Diagnostic logs. A data collection rule belongs in the app's own resource group |
| `aif-az01-stg-cloudwiz-msp-01` (`ai-01`) | Shared Foundry account, project `proj-az01-stg-cloudwiz-msp-azbrief-01` |
| `vnet-az01-og084902-cloudwiz-msp-01` (`network-01`) | Integration subnet `/27`, private endpoints in `sbn-az01-og084902-cloudwiz-msp-pe` |
| `umi-az01-stg-cloudwiz-msp-azbrief-01` | The only identity of the app |

## Rules

1. The deploying person has **Contributor** only. The script creates and attaches the identity and **assigns no roles**; it
   lists them for the administrator.
2. **Never use the shared Key Vault** `kv-az01-stg-cloudwiz-msp`. The default needs none: password hash in the app
   settings, mail through Microsoft Graph. If a secret is needed, a vault is created in the app's resource group.
3. Azure Policy: **public network access is `Disabled` during every configuration change** of an App Service and restored
   to selected networks afterwards, with the KT outbound addresses `211.47.20.25/32` and `211.47.20.26/32`. The script
   does this; do the same for changes by hand.
4. Allowed IP rules exist only in this subscription. Elsewhere the site is reachable through its private endpoint only.
5. An integration subnet named by the customer has priority. Only without one, the script takes an unused `/27` or
   creates it.
6. No VMs, no containers, no databases, no direct writes of the deploying person to the storage account.
7. Existing private endpoints and DNS links of the shared Foundry account belong to KT. Do not recreate them.

## Build and check the kit

```powershell
.\infra\appservice\Build-Package.ps1 -PythonVersion 3.12 -IncludeDeployKit
python "$HOME\.agents\skills\kt-stg-cloudwiz-deploy-kit\scripts\validate-kt-deploy-kit.py" --infra-dir infra\appservice --kit-zip artifacts\appservice\azbrief-customer-kit.zip
python -m pytest tests/test_appservice_deployment.py -o "addopts=" -q
```

The validator expects the five section titles and the settings table of `CUSTOMER_DEPLOY_KO.md`. Keep that guide near 100
lines, in plain Korean, and free of anything the customer does not have to do.

Before a release, unpack the kit outside the repository and deploy it to a test subscription with an existing plan and a
closed storage account. Then assign the roles, run the diagnostics, and analyze one update.

## When something fails at the customer

Ask for the result of **Run diagnostics** first. It calls every service with the app's identity.

| Result | Meaning |
|---|---|
| Foundry 403 | **Foundry User** is missing, or was assigned less than ten minutes ago |
| Foundry: host not found, connection failed | `privatelink.services.ai.azure.com` does not resolve in the integrated VNet |
| Model answer: warning about tokens per minute | Capacity below 100. Long updates fail with 429 however often they are retried |
| 0 subscriptions readable | **Reader** is missing for the app's identity. It used to belong to the Hosted Agent |
| Storage: permission mismatch | **Storage Blob Data Contributor** is missing |
| Storage: access denied, firewall | No blob private endpoint, or its DNS zone is not linked |
| Mail: `Mail.Send` missing | An administrator has to grant the Graph application permission |

Everything passed but a run failed: **Manual runs → View → Issues** shows stage, status, and request ID.
