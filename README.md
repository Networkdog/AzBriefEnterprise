<div align="center">

# AzBrief Enterprise

**English** | [한국어](README.ko.md)

**Azure updates, analyzed for your environment, delivered to your inbox.**

[![Python](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Microsoft Foundry](https://img.shields.io/badge/Microsoft_Foundry-Hosted_Agent-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents)
[![LangGraph](https://img.shields.io/badge/LangGraph-agent-blue.svg?style=flat)](https://github.com/langchain-ai/langgraph)
[![App Service](https://img.shields.io/badge/App_Service-web%20app%20%2B%20WebJob-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/app-service/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

App Service WebJob (cron) → Microsoft Foundry Hosted Agent → Microsoft Graph `sendMail`
· App Service web app control plane + `/admin` + `/archive` · shared plan, Storage, Key Vault and Foundry

Deploy with one command: [`scripts/deploy_appservice.ps1`](scripts/deploy_appservice.ps1) ([details](#deployment))

</div>

---

> **Looking for the Standard edition?** The Automation Runbook deployment lives in
> [Networkdog/AzBrief](https://github.com/Networkdog/AzBrief). Standard and Enterprise are
> two editions of the same AzBrief product and share its mission and analysis core.

<!-- TABLE OF CONTENTS -->
<details>
<summary>Table of Contents</summary>

- [Product identity](#product-identity)
- [Why AzBrief Enterprise?](#why-azbrief-enterprise)
- [What you get](#what-you-get)
- [Architecture](#architecture)
- [End-to-end operation](#end-to-end-operation)
- [Quick Start](#quick-start)
- [Deployment](#deployment)
  - [One-shot deploy](#one-shot-deploy)
  - [Continuous deployment (GitHub Actions)](#continuous-deployment-github-actions)
  - [Networking and access](#networking-and-access-kt--enterprise-profile)
  - [Direct Microsoft Graph mail](#direct-microsoft-graph-mail)
  - [Post-deployment steps](#post-deployment-steps)
  - [Scheduling operations](#scheduling-operations)
- [Multi-agent pipeline](#multi-agent-pipeline)
- [Admin console](#admin-console)
- [Analysis archive](#analysis-archive)
- [How the analysis works](#how-the-analysis-works)
- [Per-subscriber reports](#per-subscriber-reports)
- [Configuration](#configuration)
- [API](#api)
- [Development](#development)
- [Project structure](#project-structure)
- [Directory guides](#directory-guides)
- [Tech stack](#tech-stack)
- [Troubleshooting](#troubleshooting)
- [License](#license)

</details>

## Product identity

AzBrief Enterprise is the enterprise edition of
[AzBrief](https://github.com/Networkdog/AzBrief), not a separate product with a
different purpose. Both editions share the same analysis core and product identity;
this repository extends that foundation with a governed Microsoft Foundry runtime,
private networking, durable state and enterprise operations.

### Overview

AzBrief is an **Azure Update Intelligence Agent** for Azure administrators. It collects
Azure updates, correlates them with the tenant's actual resources, evaluates each update
on the independent axes of importance, impact and job relevance, and turns the findings
into a role-specific daily digest with evidence and concrete actions.

### Mission

**Translate every generic Azure announcement into what it means for this environment and
what the responsible operator should do next.** AzBrief closes the gap between knowing
that Azure changed and making a timely, well-grounded operational decision.

### Product direction

| Principle | Direction |
|---|---|
| **Environment before generic summary** | Ground conclusions in the tenant's real resources, configuration, health, policy, cost and regional availability |
| **Action over notification** | Go beyond describing a change to provide scoped procedures, commands, deadlines and risk warnings |
| **Coverage without silent filtering** | Analyze every collected update so retirements, security risks and adoption opportunities are not discarded before evidence is gathered |
| **One update, many responsibilities** | Adapt the same evidence for infrastructure, security, architecture and other roles, in each subscriber's language |
| **Trust before autonomy** | Keep evidence traceable, validate executable actions and fail closed when identity, permissions or model capabilities are unclear |
| **Enterprise governance by design** | Run the same intelligence mission with Entra-only access, governed Prompt Agents, private-by-default networking, observability and recoverable state |

### Goals

- Reduce the daily work of reading and triaging a high-volume Azure update feed.
- Identify affected resources, risks and opportunities from tenant evidence rather than
  inference alone.
- Deliver the next safe, specific action early enough to avoid service, security, cost and
  governance surprises.
- Give every stakeholder a briefing shaped for their role without duplicating the core
  investigation.
- Scale the original AzBrief experience into regulated environments without weakening its
  relevance, actionability or language quality.

### Vision

Make Azure change intelligence a routine operational capability: every Azure team starts
the day knowing **what changed, where it matters, why it matters and what comes next** for
its own environment. In that future, an Azure update is no longer another announcement to
read; it is evidence-backed decision intelligence ready for the people responsible for it.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Why AzBrief Enterprise?

Azure publishes dozens of updates every week. New features, service retirements, security
patches, pricing changes — each one can affect your production environment. But keeping up
is hard:

- **Volume.** Hundreds of updates per year. Only a fraction matter to you. Finding them
  means reading the feed every day.
- **No context.** Azure tells you *what* changed, but not *which of your resources are
  affected* or *what you need to do about it*.
- **One size doesn't fit all.** An infrastructure engineer needs migration steps. A security
  officer needs compliance impact. The same announcement can't serve both.

AzBrief collects Azure updates, cross-references them against your tenant's actual resources
via Resource Graph, classifies each by importance, impact and job relevance, and delivers a
consolidated daily digest — complete with CLI commands, procedures, and deadlines — straight
to each team member's inbox.

The **Enterprise** edition adds what a regulated environment needs on top of that analysis:

| | |
|---|---|
| **Governed specialist team** | One Foundry Hosted Agent owns the complete LangGraph runtime while five distinct Prompt Agents provide coordination, Resource Graph, Azure API, report-writing, and quality-review expertise |
| **No model API keys** | Foundry runs Entra-only (`disableLocalAuth`); the state account is Entra-only too. The web app's `/api/analyze` access uses its own scoped control-plane key stored in Key Vault |
| **Runs on your shared platform** | The web app and WebJob join an **existing** App Service Plan and use your existing Storage Account, Key Vault and Foundry project; the template adds only an identity, the site, one private Blob container (`azbrief`), and least-privilege role assignments |
| **Managed analysis compute** | Foundry provisions an isolated Hosted Agent sandbox per session and owns its endpoint, lifecycle, scaling, identity, and observability |
| **Admin console** | `/admin` behind Entra ID sign-in with an explicit principal allow-list — trigger a run, inspect configuration, review run history |
| **Analysis archive** | `/archive` keeps every canonical analysis version under `entries/` in private Blob Storage and provides authenticated search, filters, deep links, and audit provenance without storing subscriber PII |
| **Durable checkpoint** | The "analysed up to" watermark (`state/checkpoint.json`) only moves forward, written after a run completes, so an interrupted run repeats a window instead of skipping an update |

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## What you get

- **All updates analyzed** — No pre-filtering; every update gets a full analysis
- **Three-axis assessment** — Each update independently scored on three orthogonal axes:
  - **Importance** — the update's inherent significance in the Azure ecosystem
  - **Impact** — the effect on your actual resources, from Resource Graph queries
  - **Job relevance** — the fit to the subscriber's specific role
- **Tenant-wide correlation** — Resource Graph queries across every accessible subscription
- **Verified commands from the docs** — The Learn page an update links to is fetched and its
  `<pre>` command blocks are extracted separately from the prose, so real `az`/PowerShell
  commands survive the context budget instead of degrading into "check the Portal"
- **Triple-checked action items** — An action item is the only part of the report a reader may
  run verbatim against production, so it passes a three-layer safety gate: a deterministic
  static gate (destructive commands without a rollback, unattended `--yes`/`--force`,
  unresolved `<placeholder>` values, resource names absent from the evidence, fabricated
  deadlines), an independent adversarial LLM cross-check over the same evidence, and a policy
  gate that **strips the command** from any item that fails. Each item ships with its verdict
  badge (verified / caution required / execution withheld / cross-check not run). A non-mutating evaluation
  action is reviewed as `advisory_review`: no CLI or rollback is required, and an incomplete
  go/no-go check can be `caution` but cannot be blocked merely for lacking a command. Commands
  and state-changing Portal procedures remain fail-closed.
- **Role-based reports** — Same update, different perspective per subscriber
- **Multilingual** — Per-subscriber language from a pluggable registry (Korean, English and
  Japanese ship curated style guides; any other language still renders through fallback
  labels and a generated style guide)

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Architecture

```
App Service triggered WebJob  ──  every 5 min, python -m src.scheduler (lease-gated dispatcher)
  │
  ├─ Azure Update RSS ──────── select the digest window
  ├─ Hosted Agent endpoint ─── one complete analysis per update
  ├─ Storage blob (azbrief) ── immutable analysis archive (entries/*), then forward-only checkpoint (state/*)
  └─ Microsoft Graph ───────── per-subscriber email (Managed Identity POST /v1.0/users/{sender}/sendMail)

Microsoft Foundry Hosted Agent  ──  hosted_agent_main.py → src/hosted_agent.py
  ├─ LangGraph ──────────────── Plan → Execute → Evaluate → Report
  ├─ Prompt Agents ──────────── coordinator / Resource Graph / Azure API / report / quality
  ├─ Microsoft Learn MCP ────── primary official documentation source
  ├─ Web Search ─────────────── supplementary current/public evidence
  ├─ Resource Graph + Cost/Advisor/Health/Policy/Region/Billing evidence tools
  └─ Subscriber customization

App Service web app (Linux, Python)  ──  control-plane code and identity
  ├─ /admin ─────────────────  Entra ID sign-in (Easy Auth) + principal allow-list
  ├─ /archive ──────────────── canonical analysis browser + reader allow-list
  └─ /api/analyze ──────────── single-update analysis API (X-API-Key)
```

The WebJob and the web app ship in **one zip package** and run the same control-plane code under
the same managed identity. They own feed selection, canonical archive persistence,
checkpointing, email delivery, Admin, and API, and never construct `AzureUpdateAnalyzer` or load
`langgraph`. Both use `HostedAgentAnalyzer`, which fails closed unless the Hosted Agent endpoint is configured.

AzBrief's analysis runtime **is a Foundry Hosted Agent**. Its source is deployed directly from
`azure.yaml`; Foundry builds the image and creates an immutable version with a dedicated
endpoint and Entra identity. The Hosted Agent orchestrates five distinct persisted Prompt Agents
through the project-scoped Responses API. Resource Graph and Azure API specialists collect
complementary evidence in parallel; a coordinator plans any remaining work; a report writer creates
the briefing; and an independent quality reviewer evaluates evidence completeness and action safety.
Azure evidence tools run under the Hosted Agent identity. KQL schema discoveries use the
session-persistent `$HOME/.azbrief` directory because the deployed application package under `/app`
is read-only.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## End-to-end operation

AzBrief Enterprise deliberately separates the **control plane** from the **analysis runtime**.
The App Service web app and triggered WebJob decide which updates to process, when to process them,
and who receives the results. The Microsoft Foundry Hosted Agent owns the investigation of one
update, tenant-impact assessment, report generation, and subscriber customization.

| Boundary | State and behavior it owns | What it does not own |
|---|---|---|
| Triggered WebJob (`src.scheduler`) | Scheduled process lifetime and success/failure exit code | LangGraph, Prompt Agents, analysis tools |
| Orchestrator (`src.orchestrator`) | RSS window, concurrency, run records, digest assembly, checkpoint | Analysis judgment for an individual update |
| Archive (`src.archive`, `src.services.archive`) | Shared source document, immutable versions, list metadata, Entra reader API/UI | Subscriber-specific variants and email addresses |
| Hosted proxy (`src.agent.hosted_client`) | Versioned request/response contract and remote-call timeout | Local analysis fallback |
| Hosted Agent (`src.hosted_agent`) | Contract validation, analyzer lifetime, analysis/customization dispatch | Schedule, digest checkpoint, email delivery |
| Analyzer (`src.agent.analyzer`) | Investigation plan, tool execution, evidence-completeness review, report, safety validation | Per-recipient delivery results and processing-window commit |

### One scheduled run

```mermaid
sequenceDiagram
   autonumber
   participant Job as App Service WebJob
   participant CP as Orchestrator
   participant RSS as Azure Update RSS
   participant HA as Foundry Hosted Agent
   participant PA as Prompt Agents and tools
   participant Archive as Archive blob (azbrief/entries/*)
   participant Mail as Microsoft Graph sendMail
   participant State as Checkpoint blob (azbrief/state/*)

   Job->>CP: execute_run(run_id)
  CP->>State: Read the last safe watermark
  CP->>RSS: Fetch recent updates
  RSS-->>CP: AzureUpdate list
  CP->>CP: Filter by published_date and sort oldest first
  loop Up to MAX_CONCURRENT_ANALYSES
      CP->>HA: analyze_update(versioned request)
      HA->>PA: Resource Graph + Azure API evidence (parallel)
      HA->>PA: coordinate, execute, evaluate, write, quality-review
    PA-->>HA: Evidence-backed AnalysisResult
      HA-->>CP: versioned completed response
    CP->>Archive: Store immutable canonical AnalysisResult
   end
  CP->>HA: customize_for_subscriber for each subscriber
  HA-->>CP: Role- and language-adapted result
  CP->>Mail: Send each subscriber's digest
  CP->>State: Advance only the contiguous completed watermark
  CP-->>Job: completed or failed
```

1. `python -m src.scheduler` creates `HostedAgentAnalyzer`, `EmailService`, and
  `AzureUpdateParser`, then starts one `RunRecord`. The scheduler exits with process code `0`
  when the run is `completed` and `1` otherwise.
2. The orchestrator uses an explicit `since` value when provided. Otherwise, it chooses the
  checkpoint blob, a local-development checkpoint file, or finally 24 hours before the current
  time. A checkpoint read failure does not stop the run, so work may repeat but updates are not
  silently skipped.
3. It keeps RSS items newer than the starting point and sorts them by `published_date` in
  ascending order. That order is the basis for calculating a safe checkpoint even when
  completion order differs.
4. Updates run in parallel under the `MAX_CONCURRENT_ANALYSES` semaphore. Before each task starts,
  the orchestrator compares `RUN_TIME_BUDGET_S` with the slowest analysis observed so far. If the
  remaining time is insufficient, it leaves the item as `deferred` for the next run rather than
  starting new analysis.
5. A single-item failure is isolated from other updates. Failed items count as processed so that
  one permanently broken update cannot pin the checkpoint forever, but three consecutive
  failures stop new remote analysis. Items not yet started remain beyond the watermark.
6. Before subscriber customization, the Hosted result is stored as an immutable document under
  `entries/` in the private `azbrief` container. In environments where the archive is configured, a
  storage failure prevents the item from being marked complete at the watermark and stops both the
  digest and checkpoint. The processing window therefore cannot advance beyond the archive.
7. Stored results are collected into one set of digest candidates. The default digest includes
  every analyzed update regardless of relevance, while `should_notify` supplies relevant-item
  counts and badges. The email's shared canonical-analysis link points to the document saved
  before customization.
8. When subscribers exist, the same evidence-backed result is sent back to the Hosted Agent for
  parallel role- and language-specific customization. A failed customization falls back to the
  original analysis, and one failed email does not block other subscribers. `email_sent` is true
  when delivery succeeds for at least one recipient.

### Exact meaning of completed status

`RunRecord.status == "completed"` means the orchestration function reached the end; it does not
mean every individual analysis and email succeeded. The scheduler process exit code is based on
this status alone, so operational validation must inspect these fields together:

| Field | Meaning |
|---|---|
| `analyzed` | Number of items for which the Hosted Agent returned a valid result |
| `archived` | Number of canonical analysis documents written to durable storage |
| `archive_failed` | Number of items whose analysis completed but whose archive write failed, causing the whole run to fail closed |
| `failed` | Number of isolated item failures; failed items count as processed to prevent permanent pinning |
| `deferred` | Number of items not started because of the run-time budget and carried to the next window |
| `pending` | Number of items beyond the contiguous completed prefix that the checkpoint does not yet cover |
| `email_sent` | Whether the default digest was sent when there are no subscribers, or at least one subscriber received it otherwise |
| `checkpoint_committed` | Whether the calculated watermark actually advanced in the durable store |
| `issues` | Up to 50 redacted diagnostics explaining what went wrong and where (see below) |
| `issues_dropped` | Number of further diagnostics omitted after the 50-item cap |

A non-dry run that reaches the end with failed, pending, or deferred items, a consecutive-failure
halt, or an undelivered requested digest ends as `partial`. The scheduler treats `partial` like
`failed` (process exit code `1`). Its `error` summarizes the counts and appends the first issue,
for example `...; first issue: [analysis] 123456: Hosted Agent request failed: HTTP 424 (...)`.

The current checkpoint tracks **processing state for the analysis window**; it is not a delivery
queue. An archive write failure blocks both the digest and checkpoint, but digest delivery failure
is separate. The analyzed contiguous prefix may therefore be committed even when digest delivery
fails with `email_sent=false`, and the next scheduled run does not retry only the email. Stronger
delivery guarantees require a separate outbox or delivery checkpoint. Operators should alert on
the counters above and delivery logs together rather than relying on `completed` alone.

### Run diagnostics and logs

Each run records the specific cause of every problem in `RunRecord.issues`, so `partial` and
`failed` are never bare labels. An issue has a `stage` (`selection`, `analysis`, `deferred`,
`halted`, `archive`, `digest`, `delivery`, `checkpoint`, `run`), a `message`, the affected public
`update_id`/`update_title` or digest `week_range`, `error_type`, `status_code`, Hosted `trace_id`,
service `request_id`, and the UTC time it was recorded. Messages are passed through the same
redaction as logs (email addresses, credentials, tokens, and URL query strings are masked) and are
bounded (500 characters per message, 50 issues per run). Recipients are identified only as
`the default recipient` or `recipient #N`, never by address, and raw tenant evidence or report
content is never copied into an issue.

The Hosted Agent proxy keeps the safe service error code and the `apim-request-id` header of a
failed Responses call (`Hosted Agent request failed: HTTP 403 (PermissionDenied)`) but drops the
service's free-text message. `EmailService.last_delivery_error` exposes the transport failure type,
message, and HTTP status of the latest digest send; unexpected exceptions are reduced to their type.

The same run is traceable in the structured JSON logs through `run_id`:

| Event | Level | Meaning |
|---|---|---|
| `orchestrator_run_started` / `orchestrator_targets_selected` / `orchestrator_run_empty` | INFO | Run options, the resolved target window and count, or an empty window |
| `orchestrator_update_started` / `orchestrator_update_analyzed` / `orchestrator_update_archived` | INFO | Per-update progress with elapsed time |
| `orchestrator_update_deferred` | INFO | Update left for the next run because the run-time budget is insufficient |
| `orchestrator_update_failed` / `orchestrator_analysis_halted` | WARNING | Isolated analysis failure or consecutive-failure stop |
| `orchestrator_archive_failed` | ERROR | Archive write failed; delivery and checkpoint were withheld |
| `orchestrator_digest_started` / `orchestrator_digest_skipped` / `orchestrator_weekly_digest_complete` | INFO | Digest build and delivery per week |
| `orchestrator_recipient_not_delivered` / `orchestrator_recipient_delivery_failed` / `orchestrator_digest_partial` / `orchestrator_digest_failed` | WARNING | Rejected or failed delivery to an anonymized recipient |
| `checkpoint_read_failed` / `checkpoint_commit_failed` / `checkpoint_not_advanced` / `checkpoint_committed` | WARNING/INFO | Durable watermark read and commit outcome |
| `orchestrator_run_complete` / `orchestrator_run_failed` | INFO/ERROR | Final counters, status, error, and issue count |
| `hosted_agent_http_response` / `foundry_hosted_analysis_failed` | INFO/WARNING | Hosted Agent HTTP status, `apim-request-id`, attempt, and failure type |

### One Hosted Agent call

The web app and WebJob do not serialize domain objects directly. Pydantic models in
`src.agent.hosted_contract` define the update, operation, contract version, trace ID, and result.
The proxy places this internal contract in the input text of a Foundry Responses request and calls
it with `store=false`. The response is validated in this order:

1. Confirm that the Responses API HTTP request succeeded. Transient HTTP or network failures for
   analysis requests use exponential backoff for up to three attempts, while subscriber
   customization is attempted once to avoid amplifying overload.
2. Parse the output text as `HostedAgentResponse`.
3. Confirm that the request and response have matching trace IDs and operations.
4. Confirm that the internal status is `completed` and a result exists.
5. Validate the result again as the final `AnalysisResult`.

A contract mismatch, inactive Hosted Agent version, timeout, or remote error is a call failure.
The control plane does not construct `AzureUpdateAnalyzer` locally in that case. This fail-closed
boundary prevents development and production from silently using different analysis paths.

Pre-release evaluation uses the additional `evaluate_update` operation. It executes the same Hosted
graph and returns the canonical analysis plus bounded G-Eval, trajectory, and action-verification
summaries. Raw tenant evidence and private judge reasoning never cross this wire boundary. Campaign
artifacts keep the response `trace_id`, which joins the result to Hosted and Prompt Agent lifecycle,
tool, score, safety, and latency events in Application Insights.

When the Hosted Agent receives a request, it interprets `AZBRIEF_PROMPT_*` environment variables
as Prompt Agent role settings and clears `FOUNDRY_HOSTED_AGENT_NAME` from its internal settings.
This structurally prevents `AzureUpdateAnalyzer` inside the Hosted Agent from recursively calling
itself. The analyzer is created lazily on the first request and reused within the same sandbox
session afterward.

### Analysis state machine for one update

```mermaid
flowchart LR
  E[Resource Graph + Azure API specialists] --> P[Coordinator plan]
   P --> X[Execute]
  X --> V[Quality reviewer: evidence completeness]
  V -->|sufficient| R[Report writer]
   V -->|partial| T[Revise tasks]
   T --> X
   V -->|insufficient| P
   V -->|model error| F[Fail closed]
  R --> Q[Quality reviewer]
  Q -->|revise once| R
  Q -->|accept best grounded version| S[Action safety gate]
   S --> O[AnalysisResult]
```

**Specialist evidence collection.** The `resource_graph` and `azure_api` Prompt Agents investigate
distinct evidence surfaces in parallel. The Resource Graph specialist owns KQL authoring and result
interpretation; the Azure API specialist owns ARM, Policy, Resource Health, Service Health, Advisor,
and Cost Management/Billing evidence. Each result is strict JSON with a stable claim ID, evidence
URI, confidence, and gap. A specialist failure remains a `partial` gap so that downstream stages do
not mistake it for "no impact." The Hosted Agent fails closed if all five specialists are not
configured or if one Agent name is reused across roles.

**Plan.** The coordinator reads the update body and Microsoft Learn documentation first, then
structures investigation goals and an `AnalysisTask` list. Planning tools are limited to document
research, so this phase does not draw tenant-impact conclusions before evidence exists.

**Execute.** Each planned tool is resolved by name and called through its Pydantic input contract.
Read-only tools declared safe for concurrency run in parallel; write tools and tools whose safety
cannot be determined run serially. Based on the update type, the first execution pass automatically
adds often-missed checks for Resource Health, Policy, Service Health, Advisor, configuration
profiles, dependencies, and regional availability.

**Evaluate and revise.** The evaluator reviews not only whether tools succeeded, but also official
facts, tenant impact, resource identification, region/configuration data, and **evidence
completeness**. Sufficient evidence advances to reporting. Partial evidence revises and reruns only
the required tasks, while an insufficient investigation plan returns to planning. Separate bounds
on plan revisions, task revisions, and total iterations prevent infinite loops.

**Report.** The reporter synthesizes the evidence into the `AnalysisResult` schema. Importance
records the announcement's inherent significance, impact records its effect on the current
environment, and job relevance records its fit to the subscriber's responsibilities. URL
normalization, JSON recovery, and continuation after output-length limits are applied at this
boundary.

**Safety and quality gates.** Action items with executable commands must pass deterministic rules,
independent LLM verification, and a policy gate. Destructive commands, unresolved placeholders,
resources absent from evidence, and risky commands without rollback do not pass through unchanged.
Trajectory evaluation and G-Eval quality assessment run when configured; runtime G-Eval accepts its
single rewrite only when the score improves.

### Preserving evidence from large tool results

Tool output is not discarded when it exceeds `TOOL_RESULT_BUDGET_CHARS`. The full string is stored
in the trace-scoped `context_store`, while the prompt receives a preview and a `[ref=Rn]` handle.
The evaluator cannot conclude that a resource is absent from the preview alone; it must search the
full result through `query_tool_result` before confirming absence. The store applies per-entry and
total-size limits plus oldest-first eviction, then clears results for the trace when analysis ends.

### What the checkpoint guarantees

With parallel analysis, the fifth update may finish before the second. Saving the most recently
completed item's time would make the next run start after the unfinished second item and skip it
forever. `_WatermarkCursor` therefore advances only across the **unbroken prefix completed in
oldest-first order**.

- Successful analysis and isolated single-item failures advance the cursor.
- Items deferred for lack of time and items not started after consecutive-failure cutoff do not
  advance the cursor.
- A dry run does not write the checkpoint.
- Blob storage cannot move behind the existing value, and conditional ETag requests prevent races
  between concurrent runs.
- A checkpoint write failure does not fail the digest run. Repeating work in the next run is safer
  than skipping an update.

Admin "run now" uses the same `execute_run()` path, while manual selections leave the scheduled
digest checkpoint untouched. In-memory run records are for operational observability; the
checkpoint blob alone owns processing state that must be durable.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Quick Start

Local development uses your Azure CLI identity to invoke agents already published in a
Microsoft Foundry project. There is no Azure OpenAI/OpenAI endpoint or API key fallback.

```bash
git clone https://github.com/Networkdog/AzBriefEnterprise.git
cd AzBriefEnterprise
python -m venv .venv && .venv/Scripts/Activate.ps1  # or: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set at minimum in `.env`:

```env
AZURE_TENANT_ID=your-tenant-id
AZURE_CLIENT_ID=
AZURE_SUBSCRIPTION_ID=your-subscription-id
FOUNDRY_PROJECT_ENDPOINT=https://your-resource.services.ai.azure.com/api/projects/your-project
FOUNDRY_HOSTED_AGENT_NAME=azbrief-analysis-hosted
FOUNDRY_COORDINATOR_AGENT_NAME=azbrief-coordinator
FOUNDRY_RESOURCE_GRAPH_AGENT_NAME=azbrief-resource-graph
FOUNDRY_AZURE_API_AGENT_NAME=azbrief-azure-api
FOUNDRY_REPORT_WRITER_AGENT_NAME=azbrief-report-writer
FOUNDRY_QUALITY_REVIEWER_AGENT_NAME=azbrief-quality-reviewer
```

The five Prompt Agent names are required and must be distinct inside the Hosted Agent.
`FOUNDRY_HOSTED_AGENT_NAME` is required when running the web app or the WebJob scheduler. The
control plane does not fall back to local analysis when the Hosted Agent is absent, and the
Hosted Agent does not collapse missing specialist roles into one general-purpose Agent.

Leave `AZURE_CLIENT_ID` empty for local development, then sign in and select the subscription:

```powershell
az login --tenant <tenant-id>
az account set --subscription <subscription-id>
```

Then run:

```bash
python -m scripts.test_local list                                    # list recent updates
python -m scripts.test_local analyze --latest                        # analyze the newest one
python -m scripts.test_local analyze --from 2026-02-01 --to 2026-02-10
python -m scripts.test_local analyze --latest --jsonl results.jsonl  # export, skip email
python -m scripts.test_local resources                               # view your resource summary
```

> **Historical date ranges:** The live Azure Update RSS feed only exposes a rolling window of
> the most recent ~200 items, so months that have aged out return nothing when queried
> directly. For date-range analysis (`--from`/`--to`), AzBrief merges a locally crawled
> history archive (`data/azure_updates_history.jsonl`, de-duplicated against the live feed).
> Refresh it with `python -m scripts.crawl_azure_updates`.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Deployment

AzBrief Enterprise runs on **Azure App Service**. One Linux Python **web app** serves `/api/analyze`,
`/admin` and `/archive`; one **triggered WebJob** inside the same site drives the scheduled digest;
mail is sent either through the **shared multi-tool Logic App Standard relay** ([`logicapp/`](logicapp/README.md))
or directly from the web app / WebJob Managed Identity through **Microsoft Graph `sendMail`**.
Nothing in this topology uses Container Apps, a container registry, or Azure Communication Services.

For **KT shared MSP customer deployments** (`Contributor`-only, zero Storage writes, built-in
`admin` / `password` operator sign-in, shared Storage & Foundry with dedicated per-app Key Vault
only when needed, and pre-compiled offline `azuredeploy.json`), build the customer kits with
[`infra/appservice/Build-Package.ps1`](infra/appservice/Build-Package.ps1) (`-IncludeDeployKit`) and
follow [`infra/appservice/CUSTOMER_DEPLOY_KO.md`](infra/appservice/CUSTOMER_DEPLOY_KO.md).

### One-shot deploy

The deployment assumes these shared resources **already exist** (nothing here creates or
modifies them beyond one private blob container, Key Vault secrets and the role assignments listed below):

| Shared resource | Requirement |
|---|---|
| App Service Plan | **Linux**, Basic or higher (Always On is required for the scheduled WebJob); same region as the site |
| Storage Account | Blob endpoint reachable from the site; the template creates one private `azbrief` container (`state/*` and `entries/*`) |
| Key Vault | **Azure RBAC** authorization model |
| Microsoft Foundry | Account + project (Entra-only is fine) |

```powershell
az login
Copy-Item infra/appservice/main.parameters.example.json infra/appservice/main.parameters.json
# edit: the four shared resource IDs, foundryProjectName, webAppName, adminAllowedPrincipals ...
./scripts/deploy_appservice.ps1 -ResourceGroup rg-azbrief `
    -ParametersFile ./infra/appservice/main.parameters.json `
    -CreateAdminEntraApp -ProvisionFoundryAgents -DeployHostedAgent -RunDispatcherOnce
```

[`scripts/deploy_appservice.ps1`](scripts/deploy_appservice.ps1) (PowerShell 7, Azure CLI) runs the
whole pipeline and is safe to re-run:

1. validates the Azure CLI session and rejects a parameter file that still has `<placeholders>`;
2. with `-CreateAdminEntraApp`, creates the Entra app registration used for browser sign-in
   (otherwise pass `adminEntraClientId` in the parameter file);
3. creates the API key secret in Key Vault on first deployment (`-RotateApiKey` replaces it). The
   existence check uses the management plane, so a private-endpoint-only vault works, and the key
   is never printed;
4. deploys [`infra/appservice/main.bicep`](infra/appservice/main.bicep);
5. optionally provisions the five Prompt Agents (`-ProvisionFoundryAgents`) and deploys the Hosted
   Agent (`-DeployHostedAgent`);
6. builds the zip package with [`scripts/package_appservice.py`](scripts/package_appservice.py)
   and zip-deploys it. The Linux wheels are vendored into the zip (`.python_packages`) and there is no
   server-side build, because Oryx would serve the app from `/tmp` where the WebJob cannot see it;
7. verifies `/health`, that the `azbrief-digest-dispatcher` WebJob is registered, that
   `/api/analyze` is **not** redirected to a sign-in page, and that `/admin` rejects anonymous callers.

| Switch | Effect |
|---|---|
| `-WhatIfOnly` | Run `az deployment group what-if` and stop |
| `-SkipInfrastructure` | Code-only redeploy (package + zip deploy + checks) |
| `-InfrastructureOnly` | Stop after the Bicep deployment |
| `-RunDispatcherOnce` | Start the WebJob once after the deployment |
| `-DispatcherSchedule` | NCRONTAB cadence written to `settings.job` (default `0 */5 * * * *`) |

**What gets deployed** ([infra/appservice/main.bicep](infra/appservice/main.bicep)):

| Resource | Name | Notes |
|----------|------|-------|
| User Assigned Managed Identity | `id-{baseName}` | One identity for the web app **and** the WebJob |
| Web app | `webAppName` | Linux, `PYTHON|3.12`, Always On, HTTPS only, TLS 1.2, FTPS off, basic publishing credentials off, health check `/health` |
| WebJob | `azbrief-digest-dispatcher` | Shipped inside the zip (`App_Data/jobs/triggered`); NCRONTAB `0 */5 * * * *`, `is_singleton` |
| Easy Auth (`authsettingsV2`) | `current` | Entra ID sign-in; created only when a client ID is supplied |
| Blob container | `azbrief` | Created in the **shared** account, private (`state/*` + `entries/*`) |
| Key Vault secrets | `azbrief-api-key` (+ optional Entra client secret) | Written only when a value is supplied; the app reads them through Key Vault references |
| Role assignments | see below | Resource- or container-scoped, never account/subscription wide |

| Role | Scope |
|---|---|
| Storage Blob Data Contributor | the single `azbrief` container only |
| Key Vault Secrets User | the shared vault |
| Foundry User | the Foundry account |
| Monitoring Metrics Publisher | the Application Insights component (optional) |

**Security design (safe defaults):**

- **No stored secrets in app settings.** `API_KEY` and the Entra client secret are Key Vault
  references resolved with the managed identity.
- **Authentication is required everywhere except `/health` and `/api/analyze`.** Easy Auth runs in
  `RedirectToLoginPage` mode with `excludedPaths` limited strictly to `['/health', '/api/analyze']`.
  An anonymous request can therefore never reach `/admin` or `/archive`, so it cannot forge the
  `X-MS-CLIENT-PRINCIPAL*` headers the application authorizes against.
- **The admin console requires both** an Entra app registration and an explicit allow-list
  (`adminAllowedPrincipals`); otherwise `/admin` returns 404.
- **Deployment uses Microsoft Entra**, not basic publishing credentials
  (`disableBasicPublishingAuth=true`).
- **Keep the two identities distinct.** The web app identity is for the checkpoint, archive,
  secrets and Foundry invocation. The Hosted Agent uses its own identity to query tenant evidence;
  grant subscription Reader and service-specific data-plane roles to **that** principal.

> **One instance.** The run store and rate limiter are in process memory, and a triggered WebJob
> runs on a single instance chosen by App Service. The template pins `numberOfWorkers: 1`; if the
> shared plan scales out, the dispatcher lease still guarantees one run per schedule occurrence,
> but Admin run history is then per instance.

### Continuous deployment (GitHub Actions)

[`.github/workflows/deploy-appservice.yml`](.github/workflows/deploy-appservice.yml) deploys the
App Service control plane automatically on every push to `main` (and via manual `workflow_dispatch`):

1. runs entrypoint import checks and the deterministic `pytest` suite, then builds the reproducible
   vendored Linux package (`scripts/package_appservice.py --vendor-dependencies`);
2. signs into Azure with passwordless OIDC (`azure/login@v2` — no stored client secrets);
3. under `SelectedNetworks`, temporarily adds the GitHub runner's `/32` IP, waits for Kudu/SCM
   propagation, zip-deploys asynchronously, verifies `/health`, the `azbrief-digest-dispatcher`
   WebJob, `/api/analyze` Easy Auth exclusion, and `/admin` anonymous rejection, and always
   removes the temporary IP rule in an `EXIT` trap.

Bootstrap the federated managed identity (`id-<webAppName>-github`), least-privilege RBAC
(`Website Contributor` + `Reader` on the resource group and subnet-scoped `Network Contributor` on
Selected VNet client subnets), and GitHub repository variables (`AZURE_CLIENT_ID`,
`AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_WEBAPP_NAME`,
`AZURE_LOCATION`) once with:

```powershell
pwsh -File .\scripts\setup_github_actions.ps1 `
    -WebAppName <web-app-name> `
    -ResourceGroup <resource-group> `
    -Location koreacentral `
    -GitHubRepository <owner>/<repo> `
    -ApplyGitHubVariables
```

### Networking and access (KT & Enterprise profile)

| Parameter | Effect |
|---|---|
| `virtualNetworkSubnetResourceId` | Regional VNet integration to a pre-created subnet delegated to `Microsoft.Web/serverFarms`. Reaches the **private endpoints** of the shared Storage Account, Key Vault, and Microsoft Foundry (link the corresponding Private DNS zones to that VNet). |
| `routeAllOutboundTraffic` | Defaults to **`true`** (`vnetRouteAllEnabled: true`) so **both** RFC1918 Private Endpoint traffic and internet outbound (Azure Update RSS, Microsoft Learn) traverse the integrated VNet's firewall/NAT/UDR path. |
| `customDnsServers` | Optional list (up to 2 IPs) for enterprise DNS forwarders / firewall DNS proxies. |
| `inboundAccessMode` | Defaults to **`SelectedNetworks`** (`publicNetworkAccess: 'Enabled'` + `ipSecurityRestrictionsDefaultAction: 'Deny'`), allowing only `allowedSubnetResourceIds` (subnets with `Microsoft.Web` service endpoint) and `allowedIpRanges` (approved CIDRs). Use `Public` only for open dev environments, or `PrivateOnly` (`publicNetworkAccess: 'Disabled'`) when an inbound Private Endpoint sits in front of the site. |
| `scmUseMainIpRestrictions` | Defaults to **`true`** so the Kudu deployment site (`*.scm.azurewebsites.net`) enforces the same Selected VNet + IP allow-list unless dedicated `scmAllowedSubnetResourceIds` / `scmAllowedIpRanges` are supplied. |

`scripts/preflight_appservice.py --live` (invoked automatically by `scripts/deploy_appservice.ps1`)
validates the shared Linux plan, `Microsoft.Web/serverFarms` subnet delegation, `Microsoft.Web`
client subnet service endpoints, CIDR syntax, and Key Vault RBAC before any ARM deployment runs.
For dev/POC subscriptions without pre-provisioned platform resources, run
[`scripts/provision_appservice_platform.ps1`](scripts/provision_appservice_platform.ps1) to deploy
[`infra/appservice/platform.bicep`](infra/appservice/platform.bicep), and
[`scripts/setup_github_actions.ps1`](scripts/setup_github_actions.ps1) to configure passwordless
GitHub Actions OIDC deployment (`.github/workflows/deploy-appservice.yml`).

### Shared Logic App Standard relay or direct Microsoft Graph mail

Azure Communication Services is not used. `EmailService` (`src/email/transport.py`) supports two
enterprise transports:

1. **Shared Multi-Tool Logic App Standard Relay (`LogicAppMailTransport`)** — Recommended for KT MSP
   environments where multiple tools (`AzBriefEnterprise`, `azfirewallagent`, `armbackup`, etc.)
   share one mail gateway (`logic-az01-stg-cloudwiz-msp-sendbot-01` in shared RG
   `rg-az01-og084902-stg-cloudwiz-msp-common-01`, hosted on `asp-az01-stg-cloudwiz-msp-logic-01` and
   runtime storage `staz01stgcloudwizmsprt01` — see [`logicapp/`](logicapp/README.md)). Only the
   shared Logic App's User-Assigned Managed Identity needs Microsoft Graph `Mail.Send` (scoped via
   Exchange Online Application RBAC), while consumer apps read the trigger callback URL from Key
   Vault (`shared-mail-relay-callback-url`).
2. **Direct Microsoft Graph (`GraphMailTransport`)** — Default in the KT deployment kit (`enableMail: true`, `mailLogicAppSecretName: ""`, zero Key Vault required) while the shared Logic App is not yet provisioned. When `MAIL_LOGIC_APP_URL` is unset, the web app and WebJob call `POST https://graph.microsoft.com/v1.0/users/{sender}/sendMail` directly using their User-Assigned Managed Identity (`Mail.Send`, optionally scoped to the E5 sender mailbox via Exchange Online Application RBAC).

Until mail is enabled, `enableMail=false` (`MAIL_ENABLED=false`) and reports print to the console log.

For a manually configured **Office 365 Outlook** shared relay, use
[`logicapp/send-mail-office365/workflow.json`](logicapp/send-mail-office365/workflow.json) and the
[manual setup guide](logicapp/README.md). It preserves the same caller contract, accepts any caller
by default, pins the sender to `MAIL_DEFAULT_SENDER`, and uses a Portal-authenticated `office365`
connection instead of Graph application permissions. Configure Private Endpoint/DNS access for
all intended VNet callers separately; VNet Integration alone does not restrict inbound traffic.
The existing `send-mail` workflow and infrastructure deployers remain unchanged.

### Post-deployment steps

1. **Create the Foundry Prompt Agents** — ARM cannot create Agent data-plane objects. The
  coordinator receives Microsoft Learn MCP as its primary source and Web Search as a supplement.
  The Resource Graph specialist receives only KQL, schema, and result-retrieval FunctionTools;
  the Azure API specialist receives only ARM, Health, Policy, Advisor, Cost Management, and
  Billing FunctionTools. The Hosted Agent inserts the exact tenant GUID and configured subscription
  GUID into every Azure API request. Put the endpoint and five Agent names in `.env`. Make sure
  the project has access to an online `gpt-6-luna` deployment or specify its deployment name
  as described below. Then run:
  ```env
  FOUNDRY_COORDINATOR_WEB_SEARCH_ENABLED=true
  ```
  ```bash
    python -m scripts.provision_foundry_agents --dry-run   # preview instructions
    python -m scripts.provision_foundry_agents             # create or update
  ```
    To update only selected roles, pass a value such as `--roles resource_graph azure_api`. Then
    confirm that `python -m scripts.provision_foundry_agents --check` passes without drift in all
    five Agents, FunctionTools, server tools, instructions, or schemas. Reusing one Agent name for
    multiple roles makes both provisioning and the check fail.
2. **Configure and deploy the Hosted Agent** — Connect the existing Foundry project endpoint and
    ARM resource ID to the azd environment, then set the Prompt Agent name aliases. Because
    `azure.yaml` contains `codeConfiguration`, `azd deploy` uploads the source as a ZIP and Foundry
    builds the image. Docker and ACR are not required for this step.
  ```powershell
  $env:AZURE_DEV_USER_AGENT='microsoft_foundry_skill'
  azd env set AZURE_AI_PROJECT_ENDPOINT '<project-endpoint>'
  azd env set FOUNDRY_PROJECT_ENDPOINT '<project-endpoint>'   # required by azure.ai.agents >= 1.0
  azd env set AZURE_AI_PROJECT_ID '<project-arm-resource-id>'
  azd env set AZURE_SUBSCRIPTION_ID '<subscription-id>'
  # Only if using a single-model override: match the deployment used for provisioning.
  azd env set FOUNDRY_MODEL_DEPLOYMENT '<model-deployment>'
  azd env set AZBRIEF_PROMPT_COORDINATOR_AGENT_NAME 'azbrief-coordinator'
  azd env set AZBRIEF_PROMPT_RESOURCE_GRAPH_AGENT_NAME 'azbrief-resource-graph'
  azd env set AZBRIEF_PROMPT_AZURE_API_AGENT_NAME 'azbrief-azure-api'
  azd env set AZBRIEF_PROMPT_REPORT_WRITER_AGENT_NAME 'azbrief-report-writer'
  azd env set AZBRIEF_PROMPT_QUALITY_REVIEWER_AGENT_NAME 'azbrief-quality-reviewer'
  azd deploy azbrief-analysis-hosted --no-prompt
  azd ai agent show --output json
  ```
  `scripts/deploy_hosted_agent.ps1 -Environment <azd-env>` runs the same steps (roster check, package,
  deploy, doctor, smoke analysis) and ignores a developer's local `.env` (`AZBRIEF_SKIP_DOTENV=1`),
  so it cannot be redirected to another Foundry project. A single analysis can take 4-6 minutes on a
  slow model; the Foundry endpoint answers `500`/`424` after about 5 minutes, which the Hosted client
  retries, so size the model deployment (TPM) for the concurrent specialist calls.
3. **Grant permissions to the Hosted Agent identity** — Find the new Hosted Agent instance
   identity (`instance_identity.principal_id`) through `azd ai agent show --output json` or the
   Foundry portal. First grant **Azure AI User** (`53ca6127-db72-4b80-b1b0-d745d6d5456d`) on the
   Foundry account: without it every specialist call fails with `agents/write` 403 and the analysis
   degrades to explicit gaps. Then grant `Reader` on every subscription to be analyzed. To use
   `list_billing_accounts` or `list_billing_profiles`, grant this identity **Billing Reader** or
   equivalent read permission at the relevant billing-account scope. Granting Reader to the web
   app's managed identity instead gives the permission to the wrong principal.
4. **Optionally enable the admin console** — pass `-CreateAdminEntraApp` (or an existing
   `adminEntraClientId` plus secret) and set `adminAllowedPrincipals`. The Entra app needs the
   redirect URI printed as `entraRedirectUri`
   (`https://<site>.azurewebsites.net/.auth/login/aad/callback`); the script adds it for you when
   it can.

> **Validation scope:** The Bicep compiles cleanly and the repository tests cover the template,
> package, WebJob and workflow contracts. The subscription-level ARM preflight
> (`az deployment group validate`) needs an interactive sign-in, so run `-WhatIfOnly` once before
> the first deployment.

### Scheduling operations

| Goal | Method |
|-------------|------|
| Add a daily run time | Add an `HH:MM` UTC time under **Automatic runs** in `/admin`; it is stored in the private Admin configuration blob |
| Change the protected default time | Redeploy with `scheduleCronExpression` (UTC cron, default `0 2 * * *`) |
| Change the dispatcher cadence | Redeploy with `-DispatcherSchedule` (default `0 */5 * * * *`); the WebJob only checks and claims due schedules |
| Run immediately | Use the run button in `/admin`, or `-RunDispatcherOnce` (runs only when a schedule is due) |
| Adjust the maximum duration of one run | Set `runTimeBudgetSeconds` (default 11 h) and `webJobIdleTimeoutSeconds` (default 2 h without output) |
| Pause all scheduled runs | Set the app setting `WEBJOBS_DISABLE_SCHEDULE=1` (or `WEBJOBS_STOPPED=1`) |
| Reset the analysis window | Delete `state/checkpoint.json` in the `azbrief` container to return to the default 24-hour window |
| Review execution history | Kudu `https://<site>.scm.azurewebsites.net/api/triggeredwebjobs/azbrief-digest-dispatcher/history`, the web app's log stream, or Application Insights |

The dispatcher uses an ETag-protected lease in `state/admin-config.json`, so overlapping WebJob starts
cannot claim the same schedule occurrence. Manual Admin selections never advance the scheduled
digest checkpoint; a historical or single-update investigation therefore cannot skip work in the
next automatic digest.

> A failed WebJob run is not retried. It did not move the checkpoint, so the next dispatcher tick
> covers the same window again without paying for the same analysis twice. A platform restart
> (plan maintenance, redeploy) ends a run the same way.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Multi-agent pipeline

The outer runtime is the `azbrief-analysis-hosted` **Hosted Agent**. Inside its isolated
sandbox, `AzureUpdateAnalyzer` owns the complete LangGraph state machine, tool execution,
retries, context store, and delivery-safe result contract. Five persisted Prompt Agents provide
specialist reasoning. The Hosted Agent is the only orchestrator; Prompt Agents do not call or
schedule one another.

```env
FOUNDRY_COORDINATOR_AGENT_NAME=azbrief-coordinator
FOUNDRY_RESOURCE_GRAPH_AGENT_NAME=azbrief-resource-graph
FOUNDRY_AZURE_API_AGENT_NAME=azbrief-azure-api
FOUNDRY_REPORT_WRITER_AGENT_NAME=azbrief-report-writer
FOUNDRY_QUALITY_REVIEWER_AGENT_NAME=azbrief-quality-reviewer
```

| Specialist | Execution point | Responsibility and tool boundary |
|---|---|---|
| `coordinator` | Planning and bounded task revision | Reads the update and Microsoft Learn first, reconciles specialist findings, and creates the minimum evidence plan. It receives Learn MCP and optional Web Search but no tenant mutation tools |
| `resource_graph` | Parallel evidence pass; KQL repair throughout execution | Writes restricted-dialect Resource Graph KQL, probes schemas and empty filters, executes queries, and interprets returned property values. It receives only Resource Graph/schema/result-retrieval FunctionTools |
| `azure_api` | Parallel evidence pass | Uses read-only ARM, Policy, Health, Advisor, Cost Management, and Billing tools for facts unavailable through Resource Graph |
| `report_writer` | After evidence completeness is accepted | Produces the structured report and subscriber-specific language/role adaptation from validated evidence only |
| `quality_reviewer` | Evidence evaluation, optional G-Eval, and action safety | Rejects incomplete evidence, optionally scores faithfulness/actionability/readability/depth with at most one bounded rewrite, and independently checks executable actions |

The two evidence specialists run concurrently and return strict JSON with stable role-prefixed
claim IDs, evidence URIs, confidence, and explicit gaps. A timeout, permission error, or malformed
response becomes a `partial` gap rather than disappearing or being interpreted as zero impact.
The coordinator then plans any missing work, and the Execute/Evaluate loop performs only the
additional calls needed to close named gaps.

All five names are required and must be distinct. `src.hosted_agent.get_analysis_runtime()` fails
closed when the roster is incomplete or one Prompt Agent is reused for multiple roles. The Hosted
Agent receives the names through non-reserved `AZBRIEF_PROMPT_*` aliases in `azure.yaml`, which also
passes the exact tenant and configured subscription IDs. Only these five role aliases participate
in runtime readiness; missing or unknown settings cannot satisfy the gate.

All five Prompt Agents default to **GPT-6 Luna** (`gpt-6-luna`). The
[KT kit](infra/appservice/README.md) creates version `2026-09-22` when needed. The Python
provisioner uses an **existing deployment name**, not a model version. Changing settings alone
does not switch running Agents: update the roster to publish new versions, then run `--check`
with the same settings. Preview the selection first with `--dry-run`.

```bash
python -m scripts.provision_foundry_agents --dry-run
python -m scripts.provision_foundry_agents
python -m scripts.provision_foundry_agents --roles resource_graph azure_api
python -m scripts.provision_foundry_agents --check
python -m scripts.provision_foundry_agents --delete
```

When cleaning up project Agents, compare `azure.yaml`, source and IaC, the five-role roster, and
the active Hosted Agent version's environment variables. Abort deletion if a required name is
missing or an unexpected name is present, and remove only explicitly confirmed obsolete Agent
versions.

Each Agent's base standing instruction comes from `RUNTIME_AGENT_INSTRUCTIONS` or
`SPECIALIST_PROMPTS` in `src/agent/foundry_backend.py`. The seven domain documents under
`.github/skills/` additionally own a bounded `Foundry Runtime Guidance` section. Provisioning
loads only those compact sections and compiles a role-specific set into the immutable Foundry
Agent instruction. Resource Graph receives KQL guidance, Azure API receives service-integration
guidance, report writer receives report/language/email guidance, and quality reviewer receives the
evaluation rubric. Developer procedures, file paths, and test commands never enter model context.
A runtime-guidance change appears as instruction drift in `--check` and requires a new Prompt
Agent version.

This deterministic instruction compilation does not depend on the public-preview Foundry Skills
API. Native versioned Skills and toolbox MCP discovery remain an optional future delivery path;
if adopted, pin tested Skill versions and keep the compiled instructions as the production
fallback until private-network support and runtime behavior are production-ready.

The whole path is **read-only** with respect to your Azure resources. Models, strict output
formats, app FunctionTool declarations, optional managed tools, guardrails, and memory live on
the Foundry Agent definitions; app FunctionTools execute under the Hosted Agent identity.
AzBrief never constructs a direct Azure OpenAI/OpenAI chat client.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Admin console

Use `https://<container-app>/admin` to inspect a compact configuration checklist, subscribers,
automatic schedules, recent Azure updates, and run history. Manual analysis accepts the scheduled
checkpoint, an inclusive date range, the newest N updates, one numeric Update ID, or one Azure
Update URL. The Admin and Archive shells keep bounded main content centered in wide browser
viewports while remaining fluid on mobile. Admin operations use distinct full-width panels; each
mutation button stays in the same bordered action surface as its inputs, with the resulting list
under a separate subsection heading. Manual runs default to analysis and Archive persistence
without email delivery; selecting **Digest email** opts in to delivery, while dry-run only resolves
targets and cannot request email. Run diagnostics expose counts, Archive/checkpoint/delivery state,
and a bounded error. Opening a run shows an **Issues (N)** list with each recorded cause: stage,
message, affected update or digest week, error type, HTTP status, trace ID, request ID, and time,
plus a note when more than 50 issues were omitted. A recent update can populate the manual-run URL
directly. Console-managed
subscriber profiles can be edited in place; deployment-defined subscribers remain protected.
Management tables keep the action column first so mobile operators can act before horizontal
scrolling through secondary fields.

| Path | Description |
|------|------|
| `GET /admin` | Admin console (server-rendered, no external resources, nonce-based CSP) |
| `GET /api/admin/status` | Effective configuration summary with safe values, without secrets |
| `POST /api/admin/diagnostics` | Live connectivity probes for identity, Foundry, Storage, Key Vault, mail, and outbound network |
| `GET /api/admin/subscribers` · `POST /api/admin/subscribers` | List or add subscribers |
| `PUT /api/admin/subscribers/{email}` · `DELETE /api/admin/subscribers/{email}` | Edit or remove a console-managed subscriber |
| `GET /api/admin/schedules` | Protected deployment cron plus Admin-managed daily UTC times |
| `POST /api/admin/schedules` · `DELETE /api/admin/schedules/{time}` | Add or remove a managed daily UTC time |
| `GET /api/admin/updates` | Recent Azure updates |
| `GET /api/admin/runs` · `GET /api/admin/runs/{id}` | Run history and one-run lookup |
| `POST /api/admin/runs` | Start one bounded manual selection, limited to one concurrent run |

App Service built-in authentication (Easy Auth) handles sign-in. It validates the Entra ID
token and injects `X-MS-CLIENT-PRINCIPAL*` headers; because authentication is required on every
admin and archive path, an anonymous request never reaches the application. The application checks that identity against the `ADMIN_ALLOWED_PRINCIPALS` allow-list;
an empty list denies even authenticated users. When the console is disabled, `/admin` returns
**404**, not 403. A locked deployment should not advertise that the surface exists.

Platform authentication is configured in **RedirectToLoginPage** mode with `excludedPaths` for
the surfaces that authenticate themselves: `/health` and `/api/analyze`. Everything else —
`/admin`, `/archive` and their APIs — needs a valid Entra session, so an unauthenticated browser is
sent to `/.auth/login/aad` and an unauthenticated XHR is redirected rather than served.

With Easy Auth enabled, a disabled surface returns 404, an unauthenticated browser request returns
302, an unauthenticated API-key request returns 401, and a principal outside the allow-list receives
403. The Admin header shows the `/archive` link only when the Archive UI is enabled. The status API
reports the Archive backend location without query strings or SAS tokens and never returns a secret.

`ADMIN_REQUIRE_AUTH=false` is for local development only. Disabling it on a site without Easy Auth
permits header spoofing.

### Configuration Status and live diagnostics

Each **Configuration Status** row shows the effective configured value next to its state: the
Hosted Agent name, version, and timeout; tenant, subscription, and managed-identity client ID; the
checkpoint, Admin configuration, and Archive locations; the mail transport and subscriber count;
and whether `API_KEY` is set. URLs drop user info, query strings, and SAS tokens. Secrets appear
only as `Configured (secret hidden)`, `Not set`, or `Key Vault reference unresolved`. The Admin
configuration row shows the location the store actually uses. When `ADMIN_CONFIG_BLOB_URL` is
empty, that is `state/admin-config.json` next to the checkpoint blob, or
`state/automatic-run-state.json` in environment-only mode.

**Passed** describes a configuration check, not a live service guarantee. Even if all rows pass,
a manual run can still fail on RBAC, networking, or a Key Vault reference. **Run diagnostics**
(`POST /api/admin/diagnostics`) calls each dependency with the web app's own managed identity, the
same path a manual run uses. It returns one result per probe with the HTTP status, error code,
request ID, elapsed time, and a remediation hint.

| Group | Probes | What a failure points to |
|---|---|---|
| Managed identity | Credential construction; one token per configured audience (Foundry, Storage, Key Vault, Graph, ARM, Logic App) | `AZURE_CLIENT_ID` is not a user-assigned identity attached to the site, or the tenant is wrong |
| Microsoft Foundry | Hosted Agent definition and version; specialist Prompt Agents when the web app names them; Responses round trip | Missing `Foundry User`/`Azure AI User` (403), wrong Agent name, disabled or inactive version, Hosted container or roster startup failure |
| Storage Account | Checkpoint and Admin configuration blob reads; write to `state/diagnostics-probe.json`; Archive container listing | Missing Blob data role vs. storage firewall (`AuthorizationFailure`/`AuthorizationSourceIPMismatch`), missing container, private DNS failure |
| Key Vault access | Secret GET for each known reference, including resolved settings and pinned versions; the app closes successful responses without reading their bodies | Missing `Key Vault Secrets User`, vault firewall, missing secret or version, unresolved reference |
| Mail delivery | Logic App trigger and optional submission, or the Graph `Mail.Send` role in the token | Callback, caller/sender policy, connector or permission errors |
| Outbound network | Fetch and parse the Azure Update RSS feed | Blocked egress, empty feed or unexpected proxy response |

The results distinguish failed, warning and skipped checks. Skipped checks are **not verified**.
If a manual run still fails, open **Manual runs → View → Issues** for the affected update, stage
and correlation IDs. The diagnostics do not run a full analysis or test the Hosted Agent's own
permissions to read tenant resources.

- **Foundry:** the `store=false` round trip can start billed compute. It expects a completed
  Responses call containing the specific `invalid-request` contract rejection, not a model call.
- **Key Vault:** the App Service template sets `AZBRIEF_KEY_VAULT_REFERENCES` to a JSON map of
  setting names to references, never secret values. With an older deployment the app tries to
  discover references through ARM. If this is denied, redeploy the updated template rather than
  assuming the vault is reachable. No target means no vault test.
- **Logic App:** by default the app sends no mail. Only HTTP 400 with `TriggerInputSchemaMismatch`
  confirms the trigger rejected the incomplete probe as expected. **Send one test email via Logic
  App** (`{"send_test_email":true}`) submits one message after this check passes, without retries,
  only to the single configured `EMAIL_RECIPIENT_ADDRESS`. No subscriber list or user-entered
  address is used. A matching `202 accepted` confirms submission, not inbox delivery. Check workflow
  history before repeating an inconclusive test. Direct Graph mode never sends a test message.
- **Storage:** checks Blob properties, the listing XML and the write receipt (`201` with an ETag).
  An HTTP 200 proxy page is not a pass. Only the fixed diagnostic blob is overwritten.
- **Limits:** each probe times out after 20 seconds (150 seconds for the round trip). Only one
  diagnostic run executes at a time; a concurrent request gets 409.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Analysis archive

`https://<web-app>.azurewebsites.net/archive` is the operational interface for searching and rereading the
**shared canonical analysis source** produced by the Hosted Agent. It does not store
subscriber-specific translations or role customizations, names, or email addresses. Reanalyzing
the same Azure Update preserves a new version instead of overwriting the previous document.

The App Service control plane and its private `azbrief` container (`entries/*`) are the archive
source of truth.

Job relevance is subscriber-specific delivery context and remains email-only. It is excluded from
Archive documents, Blob metadata, list/detail API responses, browser views, and query filters.

Archive details render the canonical narrative with the same restricted Markdown vocabulary used
by email: paragraphs, headings, lists, blockquotes for `> **Term**:` concept boxes, fenced and inline
code, bold text, and allow-listed links. The browser creates DOM nodes without `innerHTML`, preserving
the report structure without executing report-supplied HTML.

| Path | Description |
|---|---|
| `GET /archive` · `GET /archive/{archive_id}` | Responsive browser shell with nonce-based CSP |
| `GET /api/archive/analyses` | Cursor search over title, summary, service, category, importance, impact, relevance, source, and date; personalized job relevance is intentionally excluded |
| `GET /api/archive/analyses/{archive_id}` | Canonical document detail with schema and hash validation |

The store is the private `azbrief` container in the existing Entra-only Storage account.
Each analysis version is one Block Blob at `entries/{reverse_epoch_ms}-{uuid}.json`, written
create-only with `If-None-Match: *`. Blob metadata from the same PUT contains the list projection,
so the detail document and search index cannot drift apart. A projection that exceeds metadata
limits is marked and restored from the full document during listing, preventing title, summary, or
service search false negatives. If identical bytes already exist after
a timeout and retry, the write is treated as idempotent success; different bytes occupying the
same ID fail as a conflict. Detail reads validate the SHA-256 payload hash and strict schema v1,
including frozen nested update, report, resource, action, and reference contracts.

The Archive Page accepts only identities validated by App Service Easy Auth. Readers are the
union of UPNs, object IDs, and group IDs in `ARCHIVE_ALLOWED_PRINCIPALS` plus every Admin principal;
an empty union denies everyone. With `publicNetworkAccess=Disabled`, email deep links open only inside
the network. Blob URLs, SAS tokens, and storage credentials are never exposed in API responses.
Storage bearer tokens are sent only to validated Azure Blob container endpoints. The deterministic
evaluator checks both forbidden PII keys and email-like values in nested free text.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## How the analysis works

Each update runs through a [LangGraph](https://github.com/langchain-ai/langgraph) state
machine owned by the Hosted Agent:

1. **Specialists** — Runs Resource Graph and Azure API evidence passes in parallel
2. **Plan** — Coordinator reads the update and specialist gaps, then builds an investigation plan
3. **Execute** — Runs any remaining tools in parallel: Resource Graph queries, Learn searches, cost
   lookups, Advisor recommendations, resource health, policy compliance, region availability
4. **Evaluate** — Quality reviewer checks completeness; coordinator revises bounded gaps
5. **Report** — Report writer produces the structured analysis and action items
6. **Improve** — Quality reviewer may request one grounded rewrite; only a better score is kept
7. **Protect** — Independently verifies executable actions before delivery
8. **Customize** — Report writer adapts the same evidence for each subscriber and language

If a Resource Graph query fails, the agent rewrites and retries it (up to 20 times). A query
that succeeds but returns nothing from an over-strict filter is probed against real data and
corrected, rather than being accepted as "no affected resources".
Service builders project decision-bearing properties explicitly. For AKS, Azure Files/Disk CSI
state comes from `storageProfile.fileCSIDriver` / `diskCSIDriver`; the Key Vault secrets-provider
add-on is kept separate and is never used as a proxy for storage CSI state.

Tool results larger than the prompt budget are not discarded: the full text is kept in an
addressable store and the agent retrieves the rest with `query_tool_result`, so a needle past
the cutoff can still be found — and an absence can be *confirmed* instead of assumed.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Per-subscriber reports

Each subscriber gets the same update rewritten for their role and language:

```json
[
  {"email": "infra@co.com", "name": "Alice", "role": "VM and networking", "language": "en"},
  {"email": "sec@co.com",   "name": "Bob",   "role": "Security & compliance", "language": "en"},
  {"email": "ops@co.com",   "name": "Carol", "role": "Cloud Architect", "language": "ko"}
]
```

Set this as the `SUBSCRIBERS` environment variable (the ARM template takes it as the
`subscribers` parameter). Each entry may also narrow responsibility with optional subscription,
resource-group, focus-service, and alert-level fields. The canonical analysis still runs once;
the Archive never stores these customized variants or subscriber PII.

### Adding a language

`src/i18n/` is the single source of truth — nothing else in the codebase enumerates language
codes. Adding one is a single registry line; everything else is optional.

1. **Register it** in `src/i18n/__init__.py`:
   ```python
   register_language(LanguageSpec(code="fr", english_name="French", native_name="Français"))
   ```
   The language is now selectable via `REPORT_LANGUAGE` or a subscriber's `language` field.
2. **Translate the UI labels** (optional) — add `src/i18n/labels/fr.py` with a `LABELS` dict.
   A partial translation is safe: missing keys fall through the fallback chain, so a missing
   key can never raise `KeyError` at render time.
3. **Write a style guide** (optional) — add `src/agent/prompts/languages/fr.py` with
   `STYLE_GUIDE` and, if useful, `TRANSLATION_NOTES`.

Regional tags normalize automatically (`fr-FR` → `fr`), and `missing_label_keys("fr")`
reports what is still untranslated.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Configuration

<details>
<summary>Environment variables</summary>

| Variable | Description | Required | Default |
|----------|-------------|:--------:|---------|
| `AZURE_TENANT_ID` | Tenant ID | Yes | — |
| `AZURE_CLIENT_ID` | User-assigned managed identity client ID; empty with local `az login` | | — |
| `AZURE_SUBSCRIPTION_ID` | Subscription (all if unset) | | — |
| `FOUNDRY_PROJECT_ENDPOINT` | Foundry project endpoint | Yes | — |
| `FOUNDRY_HOSTED_AGENT_NAME` | Complete analysis runtime invoked by the web app and WebJob | Yes¹ | — |
| `FOUNDRY_HOSTED_AGENT_TIMEOUT_S` | Timeout for one complete Hosted Agent operation | | `1800` |
| `AZBRIEF_DATA_DIR` | Hosted Agent history/pattern directory; set automatically to `$HOME/.azbrief` | | runtime-managed |
| `FOUNDRY_COORDINATOR_AGENT_NAME` | Evidence planning and bounded task revision Prompt Agent | Yes² | — |
| `FOUNDRY_RESOURCE_GRAPH_AGENT_NAME` | Resource Graph KQL authoring, repair, and result-analysis Prompt Agent | Yes² | — |
| `FOUNDRY_AZURE_API_AGENT_NAME` | ARM, Health, Policy, Advisor, Cost Management/Billing Prompt Agent | Yes² | — |
| `FOUNDRY_REPORT_WRITER_AGENT_NAME` | Structured report and subscriber-customization Prompt Agent | Yes² | — |
| `FOUNDRY_QUALITY_REVIEWER_AGENT_NAME` | Evidence, report-quality, and action-safety Prompt Agent | Yes² | — |
| `FOUNDRY_MODEL_DEPLOYMENT` | Single deployment override for all selected Prompt Agents | | — |
| `FOUNDRY_CORE_MODEL_DEPLOYMENT` | Deployment name for the managed provisioning profile | | `gpt-6-luna` |
| `FOUNDRY_CORE_REASONING_EFFORT` | Reasoning effort for that profile (`low`, `medium`, `high`) | | `medium` |
| `FOUNDRY_COORDINATOR_WEB_SEARCH_ENABLED` | Add Web Search after the coordinator's primary Microsoft Learn MCP source | | `false` |
| `FOUNDRY_AGENT_TIMEOUT_S` | Per-agent timeout | | `180` |
| `CHECKPOINT_BLOB_URL` | Blob holding the digest checkpoint (`.../azbrief/state/checkpoint.json`) | | — |
| `CHECKPOINT_FILE_PATH` | Local checkpoint file, used only when the blob URL is unset | | — |
| `ARCHIVE_BLOB_CONTAINER_URL` | Private container (`.../azbrief`) for immutable canonical analysis versions (`entries/*`) | Enterprise | — |
| `ARCHIVE_FILE_PATH` | Local archive directory when the Blob URL is unset | | — |
| `ARCHIVE_BASE_URL` | Web app base URL used in authenticated email deep links | | — |
| `ARCHIVE_UI_ENABLED` | Serve `/archive` and `/api/archive/*` | | `false` |
| `ARCHIVE_REQUIRE_AUTH` | Require an EasyAuth principal (local dev only when `false`) | | `true` |
| `ARCHIVE_ALLOWED_PRINCIPALS` | Comma-separated reader UPN/object/group IDs; Admins are included | | — |
| `RUN_TIME_BUDGET_S` | Wall-clock budget for one run; a platform restart ends the WebJob, so unfinished updates are deferred before this point | | `39600` |
| `MAX_CONCURRENT_ANALYSES` | Updates analyzed in parallel | | `3` |
| `SCHEDULE_DISPATCH_ENABLED` | The WebJob only runs when a durable schedule occurrence is due | | `false` (`true` on App Service) |
| `API_KEY` | Key for `/api/analyze` (`X-API-Key`) | | — |
| `ADMIN_UI_ENABLED` | Serve `/admin` and `/api/admin/*` | | `false` |
| `ADMIN_REQUIRE_AUTH` | Require an authenticated principal (local dev only when `false`) | | `true` |
| `ADMIN_ALLOWED_PRINCIPALS` | Comma-separated UPN/object-ID allow-list (empty denies all) | | — |
| `MAIL_ENABLED` | Enable direct Managed Identity Microsoft Graph `sendMail` (`false` = console output) | | `false` |
| `MAIL_TIMEOUT_S` | HTTP timeout for one Microsoft Graph `sendMail` request | | `60` |
| `EMAIL_SENDER_ADDRESS` / `EMAIL_RECIPIENT_ADDRESS` | From / fallback To address | | — |
| `SUBSCRIBERS` | Subscriber list (JSON) | | — |
| `REPORT_LANGUAGE` | Default report language | | `ko` |
| `CUSTOM_SYSTEM_PROMPT` | Extra analysis instructions | | — |
| `LOG_LEVEL` | Log level | | `INFO` |
| `REPORT_FILTERING_ENABLED` | Suppress `not_relevant` reports from email (`false` = deliver all) | | `false` |
| `GEVAL_ENABLED` | Enable the G-Eval quality judge | | `true` |
| `GEVAL_TARGET_SCORE` | Passing score on the 1-5 scale | | `4.5` |
| `GEVAL_RUNTIME_ENABLED` | Optional quality reviewer + one rewrite inside `analyze_update` (off in routine digests, used in campaigns) | | `false` |
| `TRAJECTORY_EVAL_ENABLED` | Rule-based agent process-quality score after each analysis | | `true` |
| `ACTION_VERIFICATION_ENABLED` | Three-layer action-item safety gate | | `true` |
| `OTEL_ENABLED` | OpenTelemetry tracing to Application Insights | | `false` |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | App Insights connection string for span export | | — |

Provisioning precedence: `--model` → `FOUNDRY_MODEL_DEPLOYMENT` → `FOUNDRY_CORE_MODEL_DEPLOYMENT`
→ `gpt-6-luna`. The first two options leave reasoning unmanaged. Omit `--model` and clear
`FOUNDRY_MODEL_DEPLOYMENT` to apply the core reasoning policy.

¹ Required by the web app and WebJob. ² All five are required inside the Hosted Agent,
must resolve to distinct Agent names, and are also required by direct local analysis scripts.

</details>

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## API

```
POST /api/analyze                  Analyze an Azure Update URL (X-API-Key when API_KEY is set)
GET  /health                       Health check
GET  /                             Service info

GET  /archive                      Authenticated canonical analysis browser
GET  /archive/{archive_id}         Browser deep link to one analysis version
GET  /api/archive/analyses         Cursor-paginated metadata search
GET  /api/archive/analyses/{id}    Validated canonical analysis document

GET  /admin                        Admin console (Entra ID sign-in)
GET  /api/admin/status             Effective configuration — no secrets
GET  /api/admin/subscribers        Subscriber list
PUT  /api/admin/subscribers/{email} Edit a console-managed subscriber
GET  /api/admin/updates            Recent Azure updates
GET  /api/admin/runs               Run history
GET  /api/admin/runs/{id}          Single run
POST /api/admin/runs               Start a run (one at a time)
```

`/api/analyze` requires `X-API-Key` when `API_KEY` is set.
`/api/admin/*` and `/api/archive/*` instead use Easy Auth principals and explicit allow-lists.

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Development

### Running tests

```bash
python -m pytest tests/ -o "addopts=" -q      # full suite
python -c "import src"                        # import check — must pass before committing
```

### Running the control plane locally

```bash
python -m uvicorn src.main:app --port 8000        # API + Admin + Archive (set ADMIN_REQUIRE_AUTH=false locally)
python -m src.scheduler                           # one control-plane run; analysis is remote
python -m scripts.package_appservice              # build dist/azbrief-appservice.zip exactly as the deploy script does
```

Run the Hosted Agent locally through the Foundry agent adapter:

```powershell
$env:AZURE_DEV_USER_AGENT='microsoft_foundry_skill'
azd ai agent run azbrief-analysis-hosted --no-client
azd ai agent invoke azbrief-analysis-hosted --local --input-file <request.json>
```

For `azd ai agent invoke`, `<request.json>` contains the inner versioned AzBrief contract
(`operation`, `update`, and `trace_id`), not an outer OpenAI Responses envelope. The
App Service control-plane proxy builds the outer envelope itself in production.

### Infrastructure

`infra/appservice/main.json` is **compiled output** — edit `infra/appservice/main.bicep` and recompile:

```bash
az bicep build --file infra/appservice/main.bicep \
  --outfile infra/appservice/main.json
```

CI fails when the compiled template drifts from the Bicep source.

### Report quality

```bash
# Generate a real-data report, score it, and iterate toward the target
python -m scripts.evaluate_report --latest --with-html --iterate 3

# Rule-based mechanical scoring only (no LLM judge)
python -m scripts.evaluate_report --latest --no-geval
```

Fleet-level measurement stratifies updates across categories with a fixed seed, so the same
seed selects the same updates and a before/after comparison stays valid:

```bash
python -m scripts.evaluate_batch --months 6 --sample 12 --seed 42
```

Long-running pre-release improvement freezes the period and untouched holdout before any source
change. Run an unchanged A/A pair to measure judge/model noise, compare candidates case-by-case,
and reject any increase in critical flaws, failed trajectories, generation errors, or blocked
actions even when the mean score rises:

```bash
python -m scripts.quality_campaign prepare --from 2026-06-01 --to 2026-08-29 \
  --sample 24 --seed 42 --holdout-ratio 0.25 --output eval_runs/campaign-q3
python -m scripts.quality_campaign run --campaign eval_runs/campaign-q3 \
  --tag baseline-a --runtime local --split diagnosis --concurrency 1 --use-azd-env
python -m scripts.quality_campaign run --campaign eval_runs/campaign-q3 \
  --tag baseline-a --runtime local --split diagnosis --concurrency 1 --use-azd-env \
  --resume-run eval_runs/campaign-q3/runs/<interrupted-baseline-a>
python -m scripts.quality_campaign compare --baseline <baseline-run> \
  --candidate <candidate-run> --noise-floor 0.15 --output eval_runs/comparison.json
```

`local` evaluates the current source with the live five-Prompt-Agent roster before deployment.
Each attempt is preserved under `attempts/`, while the final case outcome is atomically checkpointed
under `records/`; `run.json` freezes the case order,
concurrency, source hash, and immutable Agent versions, while `progress.json` records completion.
Keep campaign concurrency at 1 unless capacity has been measured: each analysis already fans out
two evidence specialists, and overlapping analyses can amplify Prompt Agent rate limits. The source
hash includes the HEAD commit, tracked binary diff, and every non-ignored untracked file path and byte.
`--resume-run` executes only missing cases and fails closed if any frozen lineage value changed.
Transient connection/rate-limit failures and report-generation placeholders are retried once after
the first pass, so a short outage does not force every successful case to run again. Exhausted case
errors and any G-Eval dimension error remain release blockers; a mean score cannot hide them.
Runner schema, rubric, threshold, or Hosted-contract drift requires a newly prepared campaign.
After an approved Hosted deployment, repeat with `--runtime hosted`. A sampled run is diagnostic;
release requires a full-period campaign (`--sample 0 --split all`) whose deployed Hosted summary has
`release_eligible=true`. The rubric and research basis are in
[the quality campaign reference](.github/skills/report-evaluation/references/quality-campaign-rubric.md).

Archive correctness and scale are evaluated without Azure calls. The default corpus creates
10,000 immutable versions and fails on cursor duplication/skips, ordering drift, filter errors,
schema/hash loss, PII keys, oversized responses, or excessive local P95 latency:

```bash
python -m scripts.evaluate_archive --records 10000
```

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Project structure

```
AzBriefEnterprise/
├── src/
│   ├── config.py               # pydantic-settings (env → Settings)
│   ├── main.py                 # App Service control plane — API + /admin + /archive
│   ├── hosted_agent.py         # Foundry Hosted Agent entry point (full analysis runtime)
│   ├── scheduler.py            # App Service WebJob control-plane entry point
│   ├── orchestrator.py         # Run registry, watermark cursor, checkpoint commit
│   ├── middleware.py           # API key auth + per-IP rate limiting
│   ├── admin/                  # Admin console (auth, configuration, readiness, page, router)
│   ├── archive/                # versioned contracts, reader auth, API, responsive browser
│   ├── agent/                  # LangGraph agent, tools, prompts
│   │   ├── models.py           # Shared Pydantic domain models & retirement countdowns
│   │   ├── analyzer.py         # Plan-Execute-Evaluate state machine
│   │   ├── foundry_backend.py  # Prompt Agent adapter + specialist collaboration
│   │   ├── hosted_client.py    # App Service → Hosted Agent proxy
│   │   ├── hosted_contract.py  # strict versioned request/response wire models
│   │   ├── tools.py            # Tool definitions (LangChain BaseTool)
│   │   ├── context_store.py    # Addressable store for oversized tool results
│   │   ├── action_verification.py  # Three-layer action-item safety gate
│   │   ├── geval.py            # G-Eval LLM-as-a-Judge report quality
│   │   ├── resilience.py       # Retry, circuit breaker, run deadline
│   │   └── prompts/            # Phase-specific prompt assembly package
│   ├── i18n/                   # Language registry and UI label bundles
│   ├── rss/                    # Azure Update RSS parser
│   ├── ui/                     # Externalized HTML templates, CSS/JS assets, Easy Auth parser
│   ├── email/                  # EmailService, HTML templates, CSS assets, Graph sendMail transport
│   └── services/               # Azure data access (incl. blob_client.py, checkpoint.py, archive.py)
├── appservice/                 # startup.sh + triggered WebJob packaged into the zip
├── infra/
│   └── appservice/             # App Service topology (main.bicep/main.json, platform.bicep, modules)
├── scripts/                    # deploy_appservice.ps1, preflight_appservice.py, setup_github_actions.ps1, package_appservice.py, Foundry & eval CLIs
├── tests/
├── hosted_agent_main.py        # root bootstrap referenced by azure.yaml
├── azure.yaml                  # Foundry Hosted Agent direct-code deployment
├── .agentignore                # Hosted Agent deployment package exclusions
├── pyproject.toml
└── requirements.txt
```

## Directory guides

Each README explains its directory's purpose, runtime connections, practical examples, invariants
to preserve, and focused validation commands. Only first-party boundaries maintained in Git have
their own guide. Directories for secrets, dependencies, caches, and runtime artifacts follow the
separate policy below.

### Application and tests

| Directory | Guide | Core responsibility |
|---|---|---|
| `src` | [`src/README.md`](src/README.md) | Map of the control-plane and Hosted Agent Python package |
| `src/admin` | [`src/admin/README.md`](src/admin/README.md) | Easy Auth, allow-list, nonce CSP, and manual runs |
| `src/agent` | [`src/agent/README.md`](src/agent/README.md) | LangGraph, Foundry adapter, tools, resilience, safety, and evaluation |
| `src/agent/prompts` | [`src/agent/prompts/README.md`](src/agent/prompts/README.md) | Phase-specific prompt assembly |
| `src/agent/prompts/languages` | [`src/agent/prompts/languages/README.md`](src/agent/prompts/languages/README.md) | Per-language style guides and translation notes |
| `src/agent/prompts/report` | [`src/agent/prompts/report/README.md`](src/agent/prompts/report/README.md) | Report schema and category frame |
| `src/ui` | [`src/ui/README.md`](src/ui/README.md) | Externalized HTML templates, CSS/JS assets, CSP font policy, shared Easy Auth parser |
| `src/email` | [`src/email/README.md`](src/email/README.md) | Responsive HTML/plain text, email CSS assets, and Microsoft Graph `sendMail` delivery |
| `src/i18n` | [`src/i18n/README.md`](src/i18n/README.md) | Language registry and fallback chain |
| `src/i18n/labels` | [`src/i18n/labels/README.md`](src/i18n/labels/README.md) | Canonical and translated UI label bundles |
| `src/rss` | [`src/rss/README.md`](src/rss/README.md) | Live RSS, history merge, and URL normalization |
| `src/services` | [`src/services/README.md`](src/services/README.md) | Azure/public API data access, unified Blob REST helper, checkpoint, and archive |
| `scripts` | [`scripts/README.md`](scripts/README.md) | Local analysis, provisioning, evaluation, and optimization CLIs |
| `tests` | [`tests/README.md`](tests/README.md) | Pytest suites and fixtures by area |

### Infrastructure and repository operations

| Directory | Guide | Core responsibility |
|---|---|---|
| `infra` | [`infra/README.md`](infra/README.md) | Index of the App Service infrastructure and KT network/deployment guides |
| `infra/appservice` | [`infra/appservice/README.md`](infra/appservice/README.md) | Bicep source of truth (`main.bicep`, `main.json`, `platform.bicep`, `modules/`) |
| `.github` | [`.github/README.md`](.github/README.md) | Repository policy, automation, prompts, and skills |
| `.github/prompts` | [`.github/prompts/README.md`](.github/prompts/README.md) | VS Code Chat prompts for long-running work |
| `.github/workflows` | [`.github/workflows/README.md`](.github/workflows/README.md) | CI and quality workflows |
| `.github/skills` | [`.github/skills/README.md`](.github/skills/README.md) | Repository knowledge indexed by task type |
| `.vscode` | [`.vscode/README.md`](.vscode/README.md) | Shared editor, task, debug, and MCP configuration with current constraints |

### Domain skill guides

| Skill | Guide | When to use it |
|---|---|---|
| Azure service integration | [README](.github/skills/azure-service-integration/README.md) | Add data-access services and Agent tools |
| Email template | [README](.github/skills/email-template/README.md) | Change email layout, labels, or the mail transport |
| Foundry architecture | [README](.github/skills/foundry-agent-architecture/README.md) | Audit Hosted/Prompt Agent and identity boundaries |
| Foundry references | [README](.github/skills/foundry-agent-architecture/references/README.md) | Review point-in-time assessments and live evidence |
| KQL Resource Graph | [README](.github/skills/kql-resource-graph/README.md) | Author, repair, and improve completeness of ARG queries |
| Language naturalness | [README](.github/skills/language-naturalness/README.md) | Improve ko/en/ja writing from corpus evidence |
| Report evaluation | [README](.github/skills/report-evaluation/README.md) | Run G-Eval and holdout evaluation |
| Report quality | [README](.github/skills/report-quality/README.md) | Check deterministic structure and completeness |

### Local and generated directories

The following directories are created during installation, execution, or evaluation and are not
Git-maintained documentation boundaries. Adding README files there would either leave them
untracked under the current `.gitignore` policy or make generated artifacts look like source, so
their purpose is documented only here.

| Path | Contents | Management |
|---|---|---|
| `.venv/` | Python virtual environment | Delete and recreate from requirements |
| `.azure/` | Local `azd` environment state | May contain secrets; never commit |
| `data/` | Update history and local analysis/pattern/retirement state | Generated by crawler/runtime; manage only required source data under a separate policy |
| `logs/` | Structured local run logs | Remove according to retention policy after diagnosis |
| `eval_runs/` | Report, HTML, and G-Eval score artifacts | Reproducible evaluation output; never commit |
| `out/` | Best-effort email preview | Do not use as the source of truth for delivery success |
| `.pytest_cache/`, `__pycache__/`, `.coverage`, `htmlcov/` | Test/interpreter caches and coverage | Safe to regenerate at any time |
| `*.egg-info/`, `build/`, `dist/` | Packaging artifacts | Regenerated during source distribution |
| `docs/` | Currently ignored local documentation/experiment space | Move product documentation to tracked READMEs or an explicit docs policy |

## Tech stack

| Area | Technology |
|------|-----------|
| Language | Python 3.10+ |
| AI framework | `langchain-core`, `langgraph`, `azure-ai-projects` 2.5+ Responses API |
| Agent runtime | Microsoft Foundry Hosted Agent + 5 persisted Prompt Agents |
| Web framework | FastAPI + Uvicorn |
| Settings | pydantic-settings |
| Logging | structlog (JSON) + OpenTelemetry / error telemetry → Application Insights |
| Azure SDKs | `azure-identity`, `azure-mgmt-resourcegraph`, `azure-mgmt-costmanagement` |
| HTTP | httpx (async) |
| HTML parsing | BeautifulSoup4 with `html.parser` (stdlib — **not** lxml) |
| IaC | Bicep → ARM |
| Compute | Foundry Hosted Agent (analysis) + App Service triggered WebJob (schedule/control) + App Service web app (API/Admin/Archive) |
| Mail | Managed Identity direct HTTP POST → Microsoft Graph `sendMail` |
| CI/CD | GitHub Actions |

<p align="right">(<a href="#azbrief-enterprise">back to top</a>)</p>

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Analysis reports no affected resources | The Hosted Agent identity has no Reader on the subscription | Grant Reader to the Hosted Agent's dedicated principal, not the web app's managed identity |
| `/admin` returns 404 | The console is disabled | Supply `adminEntraClientId` + secret **and** `adminAllowedPrincipals`, then redeploy |
| Web app startup fails with Hosted Agent configuration error | `FOUNDRY_HOSTED_AGENT_NAME` or project endpoint is missing | Deploy the Hosted Agent, then set both exact values; there is no local analyzer fallback |
| Hosted Agent returns no completed response | Agent version, dedicated identity RBAC, network, or specialist Prompt Agent dependency failed | Run the roster `--check`, inspect `azd ai agent show`/monitor, and grant the Hosted identity the required roles |
| `azd ai agent eval generate` returns `Data generation is not supported in this region` | Foundry evaluation data generation is unavailable in Korea Central | Use a supported evaluation region or register an existing dataset; the Hosted runtime is unaffected |
| Manual runs fail although every Configuration Status row passed | A setting can exist while the app lacks access to the resource | Select **Run diagnostics** under Admin > Overview, then compare the results with **Manual runs → View → Issues** |
| Resource Graph specialist is unavailable | `FOUNDRY_RESOURCE_GRAPH_AGENT_NAME` points to a missing Agent/version | Fix and provision that Agent; Hosted analysis fails closed instead of routing KQL to a general-purpose fallback |
| Billing evidence returns 403 or no visible accounts | Hosted Agent identity lacks billing-scope access, or the account type does not expose the requested profile operation | Grant Billing Reader at the relevant billing account and preserve unsupported account types as explicit gaps |
| The scheduled digest never starts | The WebJob is missing, Always On is off, or `WEBJOBS_STOPPED`/`WEBJOBS_DISABLE_SCHEDULE` is set | Check the Admin readiness checklist, then redeploy the package; the WebJob ships inside the same zip as the web app |
| The web app starts but imports fail | The package was not built by `scripts/package_appservice.py --vendor-dependencies` (no `.python_packages`) | Redeploy with `scripts/deploy_appservice.ps1`; check `az webapp log tail` |
| WebJob API answers 409 "not configured to run the web job" | `WEBSITE_SKIP_RUNNING_KUDUAGENT` is not `false` | Set it (the Bicep does) |
| Blob or Key Vault calls get 403 although the roles exist | The shared Storage/Key Vault have public network access disabled (often by policy) | Set `virtualNetworkSubnetResourceId` (delegated `Microsoft.Web/serverFarms` subnet) and add private endpoints + private DNS zones for blob and vault in that VNet |
| Key Vault references show as unresolved | The identity lacks Key Vault Secrets User, the secret does not exist, or the vault is not reachable from the site's VNet | Check the role assignment, the secret name, and VNet integration; the portal shows the reference status |
| `/api/*` calls get a sign-in redirect | A path is missing from Easy Auth `excludedPaths` | Add it to `globalValidation.excludedPaths` in `main.bicep` and redeploy |
| Email is printed to the console instead of sent | `enableMail` (`MAIL_ENABLED`) is false or recipients are unset | Grant the web app's Managed Identity Microsoft Graph `Mail.Send` and redeploy with `enableMail=true` |
| Graph `sendMail` returns 403 | The web app's Managed Identity lacks Microsoft Graph `Mail.Send` or an Application Access Policy blocks the sender mailbox | Grant `Mail.Send` (Application) to `identityPrincipalId` and allow `emailSenderAddress` |
| A window was analysed twice | A previous run failed before committing | Expected: the checkpoint only advances after a completed run |

## License

MIT — see [LICENSE](LICENSE).
