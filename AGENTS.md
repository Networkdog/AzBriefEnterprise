# Agent Guidance & Codebase Navigation Map

The canonical project rules, coding standards, and learnings live in [`.github/copilot-instructions.md`](.github/copilot-instructions.md); read and follow them before changing this repository.

This project uses Microsoft Foundry Agent Service (1 Hosted Agent + 6 persisted Prompt Agents). Before working on Foundry agents, load the `vscode-microsoft-foundry` skill (in VS Code) and `microsoft-foundry` skill first.

## Mandatory Execution Rules

1. **Always activate `.venv` first**:
   - Windows PowerShell: `& .\.venv\Scripts\Activate.ps1`
   - Linux / Cloud Shell: `source .venv/bin/activate`
2. **Verify before finishing**:
   - `python -c "import src, src.main, src.scheduler, src.hosted_agent"` must pass.
   - `python -m pytest tests/ -o "addopts=" -x` must pass.
   - Recompile `infra/appservice/main.json` (`az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/main.json`) whenever `infra/appservice/` Bicep changes.
3. **Synchronize documentation**: Update both `README.md` (English) and `README.ko.md` (Korean) alongside `.github/copilot-instructions.md` and affected directory `README.md` / `SKILL.md` files.

## Fast Codebase Lookup Map (Where to Find Everything)

| Architectural Layer | Path | Responsibility & Boundaries |
|---|---|---|
| **Analysis Core (Hosted Agent)** | [`src/hosted_agent.py`](src/hosted_agent.py), [`src/agent/`](src/agent/README.md) | LangGraph Plan-Execute-Evaluate-Report state machine (`analyzer.py`), Foundry Responses adapter (`foundry_backend.py`), standing instructions (`foundry_instructions.py`), LangChain tools (`tools.py`), G-Eval (`geval.py`), safety verifier (`action_verification.py`). **Must never import FastAPI or `src/ui/`.** |
| **Data-Access Services** | [`src/services/`](src/services/README.md), [`src/rss/`](src/rss/README.md) | Headless Azure SDK / REST / Blob stores (`resource_graph.py`, `azure_rest.py`, `cost_management.py`, `billing.py`, `microsoft_learn.py`, `checkpoint.py`, `archive.py`, `admin_config.py`, `feedback.py`) and RSS parser (`rss/parser.py`). Data access only — no business logic or HTML. |
| **Localization & Display Domain** | [`src/i18n/`](src/i18n/README.md), [`src/report_presentation.py`](src/report_presentation.py) | Single-source language registry (`ko` canonical, `en`, `ja`), UI label bundles (`i18n/labels/`), feedback copy (`i18n/feedback_labels.py`), and shared narrative/impact normalization. |
| **Control Plane Entry Points** | [`src/main.py`](src/main.py), [`src/scheduler.py`](src/scheduler.py), [`src/orchestrator.py`](src/orchestrator.py), [`src/mcp_server.py`](src/mcp_server.py) | App Service FastAPI app (`/health`, `/api/*`, `/admin`, `/archive`, `/feedback`, `/mcp`) and triggered WebJob dispatcher (`azbrief-digest-dispatcher`). Delegates all analysis to `HostedAgentAnalyzer` over [`src/agent/hosted_contract.py`](src/agent/hosted_contract.py). |
| **Web UI & Design Assets** | [`src/ui/`](src/ui/README.md) | Externalized HTML templates (`src/ui/templates/*.html`), CSS stylesheets & client JS (`src/ui/assets/*.{css,js}`), CSP font policy, and shared Easy Auth principal parser (`src/ui/auth.py`). Feature `page.py` files (`admin/page.py`, `archive/page.py`, `feedback/page.py`) are thin adapters only. |
| **Email Rendering & Mail Transport** | [`src/email/`](src/email/README.md), [`logicapp/`](logicapp/README.md) | Email HTML formatters (`templates.py`), externalized email CSS (`src/email/assets/*.css`), delivery service (`service.py`), shared multi-tool Logic App Standard relay (`LogicAppMailTransport`), and direct Graph `sendMail` (`GraphMailTransport`). |
| **App Service Infrastructure (KT & Enterprise)** | [`infra/appservice/`](infra/appservice/README.md) | Single deployment topology: KT Contributor-only customer kit (`Build-Package.ps1`, `Deploy-AppService.ps1`, `deploy.config.example.json`, `azuredeploy.json`, `CUSTOMER_DEPLOY_KO.md`), shared App Service Plan/Storage/Key Vault/PEs, built-in `password` + `entra` auth, and dev platform bootstrap (`platform.bicep`). |
| **Deployment & Quality Tooling** | [`scripts/`](scripts/README.md), [`.github/workflows/`](.github/workflows/README.md) | Read-only preflight (`preflight_appservice.py`), deterministic Linux-wheel packager (`package_appservice.py`), one-shot App Service deploy (`deploy_appservice.ps1`), dev foundation (`provision_appservice_platform.ps1`), GitHub OIDC setup (`setup_github_actions.ps1`), Foundry provisioning (`provision_foundry_agents.py`, `deploy_hosted_agent.ps1`), and CI/CD (`ci.yml`, `deploy-appservice.yml`). |

