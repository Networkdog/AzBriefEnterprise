---
name: foundry-agent-architecture
description: 'Audit and improve AzBrief Microsoft Foundry architecture. Use when: Hosted Agent, Prompt Agent, multi-agent, agent loop, agent harness, Foundry skills, toolbox, agent instructions, roster validation, planning evaluation reporting agents, classic Agents API migration, unnecessary agent implementation.'
---

# Foundry Agent Architecture

This is a GitHub Copilot developer skill, not a Foundry Agent runtime instruction.
Runtime standing instructions for Prompt Agents live in `src/agent/foundry_instructions.py`.

## When to Use

- Auditing whether AzBrief uses Prompt Agent or Hosted Agent capabilities correctly
- Changing `src/agent/foundry_backend.py`, the Plan-Execute-Evaluate graph, specialist roles, or roster validation
- Adding Foundry tools, toolbox skills, standing instructions, or Agent Service evaluation
- Reviewing agent-loop reliability, concurrency isolation, or unnecessary orchestration

## Architecture Truth

AzBrief's complete LangGraph Plan-Execute-Evaluate-Report harness, quality-correction loop, and subscriber customization run in the `azbrief-analysis-hosted` Microsoft Foundry **Hosted Agent**. It is the only orchestrator. Five distinct immutable **Prompt Agent** roles provide coordinator, Resource Graph, Azure API, report-writer, and quality-reviewer expertise through the project-scoped Responses API with `agent_reference`.

The two evidence specialists run concurrently. Resource Graph owns KQL authoring, schema probing, result interpretation, and KQL repair. Azure API owns read-only ARM, Health, Policy, Advisor, Cost Management, and Billing FunctionTools. The report writer receives validated evidence; the quality reviewer owns evidence sufficiency, semantic G-Eval, bounded correction feedback, and action safety. Missing roles or duplicate Agent names fail closed.

Azure App Service (Linux Python web app + triggered WebJob) is the control plane only: FastAPI/Admin/Archive, RSS selection, scheduler, immutable canonical analysis storage, forward-only checkpoint, and direct Managed Identity email delivery via Microsoft Graph `sendMail`. `src/main.py` and `src/scheduler.py` instantiate `HostedAgentAnalyzer`, never `AzureUpdateAnalyzer`. Missing Hosted Agent configuration fails closed; do not reintroduce an in-process fallback.

The two runtimes have separate identities. The App Service UAMI owns Key Vault, the unified `azbrief` container (`state/*` and `entries/*`), Admin, Archive UI, and Microsoft Graph `Mail.Send`. The Hosted Agent's automatically created identity owns Azure evidence queries and Prompt Agent/model access. Never grant tenant evidence permissions to the wrong identity merely because the web app previously ran the graph.

## Procedure

1. Read the [current assessment](./references/assessment.md) and the current official Microsoft Foundry Agent documentation.
2. Identify the controlling path, not only configuration wiring:
   - `src/hosted_agent.py`
   - `src/agent/hosted_contract.py`
   - `src/agent/hosted_client.py`
   - `src/agent/foundry_backend.py`
   - `src/agent/analyzer.py`
   - `scripts/provision_foundry_agents.py`
   - `azure.yaml`
   - `infra/appservice/main.bicep`
3. Classify every Prompt Agent as exactly one of the five specialist roles (`coordinator`, `resource_graph`, `azure_api`, `report_writer`, `quality_reviewer`). Never reuse one Agent name across roles.
4. Verify local tool calls are executable and role-scoped. Prompt Agent client-side `tools=`/`bind_tools()` are not automatically honored; AzBrief uses an allow-listed JSON bridge for coordinator planning and a bounded native Responses function loop for evidence specialists.
5. Require structured, evidence-addressable outputs from Resource Graph and Azure API specialists. Every claim has a role-prefixed ID, evidence URI, confidence, and explicit gaps. A failed specialist becomes a `partial` gap, never an empty success.
6. Keep loop state per analysis. Never store evidence or rewrite feedback in shared analyzer fields used by concurrent runs.
7. Fail closed when coordinator, evidence-completeness, report-writer, or quality-reviewer calls fail. Never translate a reviewer error into `sufficient` or a specialist error into confirmed absence.
8. Preserve transient error details so outer retry and circuit-breaker logic can classify 429/503/529 correctly. Do not cross-fallback from one specialty to another.
9. Run `python -m scripts.provision_foundry_agents --check` before deploying the Hosted Agent. Provisioning owns unique names, exact role-scoped FunctionTools/MCP tools, and strict evidence schemas; missing, stale, duplicate, or retired app-owned definitions fail the check. Non-app-owned managed tools are preserved only outside app-owned role boundaries.
   Foundry adds a trailing slash to persisted MCP URLs and wraps allowed tool names in `allowed_tools.tool_names`; canonicalize these service forms before drift comparison.
   Verify all five roles with `--dry-run`: the core profile defaults to `gpt-6-luna` and `medium` reasoning. Use `FOUNDRY_CORE_MODEL_DEPLOYMENT` for an alias; `--model` or `FOUNDRY_MODEL_DEPLOYMENT` overrides the profile without managing reasoning. Re-provision and run `--check` with matching options; Hosted runtime calls still use `agent_reference`.
10. Enforce evidence ownership. Coordinator uses Microsoft Learn MCP first and Web Search only as a public supplement. Resource Graph uses only KQL/schema/result tools. Azure API uses only read-only management/commercial APIs. Web Search is never tenant-state evidence.
   Derive the top primary Regions from Resource Graph. A GA/Preview report must distinguish feature rollout
   evidence from provider/resource-type deployability and expose an explicit outcome per Region.
11. Avoid duplicate execution: when the parallel specialist pass (`SPECIALIST_CONTEXT_HEADER`) has already gathered Resource Graph and Azure API evidence, `_execution_node` skips redundant deterministic auto-enrichment injections.
12. Keep current Agent Service contracts: immutable Prompt Agent `create_version`, Hosted Agent direct-code deployment through `azure.yaml`, `responses.create`, and one-shot analysis requests. Preserve unrelated managed tools when publishing a new instruction/model version and replace app-managed server tools when their URL, connection, or policy drifts.
13. Keep the wire contract strict and versioned. `HostedAnalysisRequest` and `HostedCustomizationRequest` carry complete domain payloads; responses must match both `trace_id` and `operation`. Invoke the dedicated Responses endpoint with `?api-version=v1` and `store=false`: AzBrief is one-shot and does not need the resilient task subsystem. Never send Python object reprs across the boundary.
   `HostedEvaluationRequest` is a pre-release-only operation on the same contract. It returns the
   canonical analysis plus bounded G-Eval, trajectory, and action-verification summaries. It must
   not return raw tenant evidence or private judge reasoning.
14. Prevent recursion. `src/hosted_agent.py` maps the five non-reserved `AZBRIEF_PROMPT_*` specialist aliases, validates a complete distinct roster, and clears `foundry_hosted_agent_name` before constructing `AzureUpdateAnalyzer`.
15. Keep the control plane decoupled from `langgraph` and `src/agent/analyzer.py`: shared Pydantic domain models live in `src/agent/models.py`.
16. Treat `/app` as read-only in Hosted Agent code deploys. Persist KQL schema caches under `$HOME/.azbrief`, and keep optimization writes best-effort so a storage problem cannot invalidate a finished report.
17. Re-score with the rubric below. Make one focused improvement, validate it, and repeat until remaining gaps require a preview dependency or live resource change.
   For release work, use `scripts/quality_campaign.py`: freeze the period and holdout, establish A/A
   noise, compare paired runs, and require a full-period deployed Hosted run before approval.
18. Keep analysis archival outside the Hosted Agent. Persist the canonical pre-subscriber result in the App Service/WebJob (`entries/*` inside the private `azbrief` container) before digest delivery or checkpoint progress; a configured archive failure fails closed. Never archive subscriber PII or job relevance, which belongs only to personalized email delivery.
19. Before deleting obsolete Foundry Agents, compare project inventory with `azure.yaml`, the five-role roster, and the active Hosted version's environment variables. Block cleanup if a required name is missing or an unexpected name is present; delete only the explicit obsolete allow-list and rerun `--check` afterward.

## Impossible-Perfect Rubric

Use a 1-5 anchored scale for each dimension. `5` is a theoretical ideal with live proof across failures, scale, security, and upgrades; `4` is production-excellent. Never award 5 while any known gap exists.

- Runtime/type fit and terminology
- Five-role specialization, unique names, and standing instructions
- Tool and skill utilization
- Specialist evidence contracts and provenance
- Harness/loop correctness and fail-closed behavior
- Concurrency and tenant-evidence isolation
- Retry, timeout, cleanup, and roster refresh behavior
- Tracing, trajectory evaluation, and bounded report quality correction
- Deployment readiness and configuration drift detection
- Upgrade path to current Agent Service, Hosted Agents, and toolbox Skills

Record both the score and concrete evidence. A score change without a test, trace, diff, or live read-only check is not an improvement.

Every Prompt Agent invocation logs a trace-correlated lifecycle without chain-of-thought: Agent and
response IDs, role/task, prompt/output fingerprints and sizes, model/status, token usage, latency,
tool argument fingerprints, and validated specialist claim/evidence/gap summaries. The Hosted request,
G-Eval, action verification, trajectory, and final report events must carry the same `trace_id`.

## Validation

Always activate the virtual environment first.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests\test_foundry_backend.py tests\test_foundry_multi_agent.py tests\test_analyzer.py tests\test_critic.py tests\test_provision_foundry_agents.py -o "addopts=" -q
python -m pytest tests\test_hosted_contract.py tests\test_hosted_client.py tests\test_hosted_agent.py tests\test_api.py tests\test_scheduler.py tests\test_orchestrator.py -o "addopts=" -q
python -c "import src"
az bicep build --file infra\appservice\main.bicep --outfile infra\appservice\main.json
$env:AZURE_DEV_USER_AGENT='microsoft_foundry_skill'
azd show
python -m scripts.provision_foundry_agents --dry-run
python -m scripts.provision_foundry_agents --roles resource_graph azure_api
python -m scripts.provision_foundry_agents --check
```

`--check` is read-only but requires Foundry data-plane access. Do not run create/update/delete operations as part of a unit test. Tests must override every `FOUNDRY_*` environment variable with an explicit value, including an empty string, so `.env` cannot leak into the test process.

## Skills and Toolbox

The repository Skill documents are the detailed domain source of truth. Each runtime-relevant
Skill has exactly one bounded `Foundry Runtime Guidance` section containing only operational
rules for models. `scripts/provision_foundry_agents.py` maps those sections to Agent purposes and
compiles them into immutable Prompt Agent instructions. Never inject the rest of a Skill document:
developer procedures, file maps, test commands, and historical notes dilute the model context.
Run `--check` after every runtime-section change; instruction drift requires a new Agent version.
The report writer and quality reviewer must remain distinct, and the reviewer may request at most
one evidence-preserving rewrite that is retained only when the score improves.

Native Foundry Skills and toolbox MCP discovery are a separate public-preview delivery mechanism.
Do not make them a production prerequisite without explicit approval and a rollback path. When
adopted, use the versioned Skills API, pin tested versions, and load them progressively through
toolbox MCP resources. Keep deterministic compiled guidance as the fallback until Skills support
meets the deployment's networking and availability requirements.
