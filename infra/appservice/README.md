# Azure App Service (Linux) Deployment — Dev GitHub Actions & KT Customer `.ZIP` Kit

AzBrief Enterprise runs natively on a single **Azure App Service (Linux)** Web App (including the singleton triggered WebJob `azbrief-digest-dispatcher`) with **Azure Blob Storage**, **Azure Key Vault**, **Microsoft Foundry Hosted Agent**, an optional **Shared Logic App Standard Mail Relay** ([`logicapp/`](../../logicapp/README.md)), and a dedicated **User-Assigned Managed Identity** (`System-Assigned` disabled) — **no Azure Container Apps, no Azure Container Registry (ACR), and no Docker runtime are required**.

This directory supports two operational deployment tracks:

1. **Developer Subscription CI/CD (GitHub Actions)**: Push to `main` (or trigger `workflow_dispatch`) in [`.github/workflows/deploy-appservice.yml`](../../.github/workflows/deploy-appservice.yml) to verify imports/tests, vendor Linux wheels, and deploy automatically via passwordless OIDC (`scripts/setup_github_actions.ps1`).
2. **KT Customer Site `.ZIP` Delivery Kit**: Build once (`.\infra\appservice\Build-Package.ps1 -PythonVersion 3.12 -IncludeDeployKit`), transfer `artifacts/appservice/azbrief-customer-kit.zip` (and optional `shared-mail-logicapp-kit.zip`) to the customer workstation/jumpbox, and run `Deploy-AppService.ps1` / `deploy-appservice.sh` using **only Azure CLI (`az`)** — no Node.js, Python, Docker, Bicep CLI, or PyPI access needed at the customer site.

---

## Files in `infra/appservice/`

| File | Purpose |
| --- | --- |
| `Build-Package.ps1` / `build-package.sh` | Cross-platform builders creating `artifacts/appservice/azbrief.zip` (control plane + triggered WebJob + vendored Linux `manylinux` wheels + LF `startup.sh` + `.sha256`), pre-compiling `azuredeploy.json`, and producing `azbrief-customer-kit.zip` + `shared-mail-logicapp-kit.zip` (`-IncludeDeployKit`). |
| `Deploy-AppService.ps1` / `deploy-appservice.sh` | **Track 2 (KT Customer `.ZIP` Deploy)**: Idempotent PowerShell / Bash deployment scripts supporting zero-argument `./deploy.config.json` execution, KT Azure Policy-compliant private App Service (`publicNetworkAccess: Disabled`), User-Assigned Managed Identity provisioning, zero deployer Storage writes, and 3-tier direct Kudu `.ZIP` streaming (`kudu_direct` → `kudu_resolve` → `kudu_temp_scm_ip`). |
| `deploy.config.example.json` | Canonical single-file JSON configuration template pre-filled for KT CloudWiz MSP shared infrastructure (`/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa`, `rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`, initial built-in operator `admin` / `ktcloud!ab` salted `scrypt` verifier). |
| `CUSTOMER_DEPLOY_KO.md` | Korean 3-step customer-site deployment & RBAC handoff guide bundled inside `azbrief-customer-kit.zip`. |
| `azuredeploy.json` / `main.json` | Pre-compiled ARM JSON built from `main.bicep` so closed-network jumpboxes never need to download the `az bicep` binary. |
| `main.bicep` / `shared-private-endpoints.bicep` / `storage-setup.bicep` / `keyvault-setup.bicep` | Declarative Bicep templates for shared-infrastructure or standalone App Service + User-Assigned Managed Identity + Private Endpoints + Log Analytics `allLogs` diagnostic settings. |
| `startup.sh` | LF-normalized Linux startup script placing `.python_packages/lib/site-packages` ahead of `$PYTHONPATH`, ensuring WebJob executability, and starting single-process Uvicorn. |
| `platform.bicep` | Dev/POC shared-foundation bootstrapper (`scripts/provision_appservice_platform.ps1`). |

---

## Track 1: Developer Azure Subscription via GitHub Actions

1. Bootstrap OIDC and GitHub Actions repository variables once (`./scripts/setup_github_actions.ps1 -ApplyGitHubVariables`).
2. Pushing to `main` runs `import` and `pytest` verification, builds the vendored App Service + WebJob `.ZIP` package, and deploys via passwordless OIDC.

---

## Track 2: KT Customer Site `.ZIP` Deployment

### 1. Build the Customer Delivery Kits

```powershell
.\infra\appservice\Build-Package.ps1 -PythonVersion 3.12 -IncludeDeployKit
```

```bash
./infra/appservice/build-package.sh --python-version 3.12 --include-deploy-kit
```

Produces:
- `artifacts/appservice/azbrief-customer-kit.zip` — AzBrief App Service + WebJob turnkey deployment kit for dedicated RG `rg-az01-og084902-stg-cloudwiz-msp-azbrief-01` (reusing `asp-az01-stg-cloudwiz-msp-web-01`, `staz01stgcloudwizmsp01`, `kv-az01-stg-cloudwiz-msp`, `law-az01-stg-cloudwiz-msp`, and `aif-az01-stg-cloudwiz-msp-01/projects/proj-az01-stg-cloudwiz-msp-01`).
- `artifacts/appservice/shared-mail-logicapp-kit.zip` — Shared multi-tool Logic App Standard email relay kit deployed into dedicated RG `rg-az01-og084902-stg-cloudwiz-msp-mail-01` (reusing `asp-az01-stg-cloudwiz-msp-logic-01` + `staz01stgcloudwizmsprt01`, usable by AzBrief, `azfirewallagent`, `armbackup`, and internal scripts; see [`logicapp/README.md`](../../logicapp/README.md)).

### 2. Deploy at the Customer Site (Zero Config Edits + Zero CLI Flags)

#### Scenario A: Existing KT Shared Plan, Key Vault, Storage & Log Analytics (Recommended)

```powershell
Copy-Item .\deploy.config.example.json .\deploy.config.json
.\Deploy-AppService.ps1
```

```bash
cp ./deploy.config.example.json ./deploy.config.json
chmod +x deploy-appservice.sh && ./deploy-appservice.sh
```

- **KT Policy & 6 Governance Principles Compliant on First `PUT`**: Creates `app-az01-stg-cloudwiz-msp-azbrief-01` inside its dedicated RG (`rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`) reusing shared compute/storage/Key Vault/Foundry/VNet (no VMs, no Container PaaS/Docker, no Database services), with `publicNetworkAccess: 'Disabled'`, `httpsOnly: true`, `minTlsVersion: '1.2'`, RG governance tag inheritance, and Linux `allLogs` diagnostic settings without creating forbidden Private DNS Zones. Adding allowed IPs (`allowedIpCidrs` or temporary `kudu_temp_scm_ip`) is strictly limited to the dev/test subscription `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`) and blocked in all other subscriptions.
- **User-Assigned Managed Identity Only (`SystemAssigned` Disabled) & `Contributor`-Safe**: Attaches `id-az01-stg-cloudwiz-msp-azbrief-01` (`keyVaultReferenceIdentity` + `AZURE_CLIENT_ID`), performs **zero** `Microsoft.Authorization/*` Role Assignments and **zero** Storage Account writes during deployment, and lazily creates its isolated Blob container (`azbrief`) on first runtime write.
- **Built-In Initial Operator Sign-In**: Initial sign-in at `/login` (`/admin`, `/archive`) uses `admin` / `ktcloud!ab` verified against a salted OWASP `scrypt` hash (or Key Vault secret when `-UseKeyVaultSecret $true -AdminPassword <SecureString>` is supplied).

#### Scenario B: Standalone Provisioning (New Plan + Storage + Key Vault)

Clear the shared resource IDs in `deploy.config.json` (adding `-AssignRoleAssignments` / `--assign-rbac` when running as `Owner`).
