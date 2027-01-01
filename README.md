<div align="center">

# AzBrief Enterprise

**English** | [한국어](README.ko.md)

**Every Azure update, explained for your environment.**

[![Python](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Microsoft Foundry](https://img.shields.io/badge/Microsoft_Foundry-Prompt_Agents-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/foundry/agents/overview)
[![App Service](https://img.shields.io/badge/App_Service-web%20app%20%2B%20WebJob-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/app-service/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

</div>

AzBrief reads the Azure Updates feed and writes a short article about each announcement: what
changed, what the service does, what it means for **your** Azure resources, and what to do, if
anything. The articles are kept in a searchable Archive and sent as an email digest.

> The Automation Runbook edition lives in [Networkdog/AzBrief](https://github.com/Networkdog/AzBrief).
> Enterprise shares its mission and adds Entra-only access, private networking, an Admin console,
> and an Archive.

- [What an article contains](#what-an-article-contains)
- [How it works](#how-it-works)
- [Large environments](#large-environments)
- [Quick start](#quick-start)
- [Deployment](#deployment)
- [Permissions](#permissions)
- [Networking](#networking)
- [Operation](#operation)
- [Admin console and diagnostics](#admin-console-and-diagnostics)
- [Archive](#archive)
- [Subscribers](#subscribers)
- [Configuration](#configuration)
- [API](#api)
- [Development](#development)
- [Upgrading from the Hosted Agent version](#upgrading-from-the-hosted-agent-version)
- [Troubleshooting](#troubleshooting)

## What an article contains

Azure announcements are a few sentences long and assume that the reader knows the service. AzBrief
rewrites them the way a Cloud Solution Architect who knows the organization would explain them to
a colleague, for people who design, build, or operate workloads on Azure.

| Part | Content |
|---|---|
| **Explanation** | A technical blog style article of one to two minutes. It says what the service does, how this was handled before, what is different now, and which conditions decide whether it can be used. Readers do not need experience with the service |
| **Pictures** | One to three drawings of what is hard to say in words: which way the traffic takes now, how long a version is supported, which copy takes over. They show the idea and the one condition that decides. A table or an official diagram accompanies them where it helps |
| **Our environment** | How the affected workloads are configured today and what follows for them. Resources are grouped by the kind of impact and listed by subscription, because teams know their workload by its name |
| **Tasks** | Only when something stops working, loses support, becomes insecure, or has a deadline. Deadline, targets, steps, caution, and a way back. Most updates have none |
| **Sources** | The official documents the article is based on |

Titles of articles, sections, pictures, and tasks are phrases that end with a noun (*End of support for
Java 8, 11 and 17*), never sentences.

## How it works

```text
App Service (Linux, one site, one managed identity)
  WebJob, every 5 minutes    claims a due schedule and runs the digest
  Web app                    /admin  /archive  /api/analyze, manual runs

  for each update
    1 collect    code        announcement, linked documents, and the links inside them
    2 research   agent       picks the documents to read (two levels deep, plus Learn search)
                             and queries how the affected resources are configured
    3 write      agent       article and actions from the full documents
    4 check      code        links, dates, numbers, resource names, length; one rewrite if needed
    5 illustrate agent       fills in a scene for each idea that needs a picture; code draws it, and
                             code and the reviewer compare it with the sources
    6 edit       agent       judges every sentence and rewrites what a native would not say; code
                             takes over only rewrites with the same numbers, names, and links
    7 publish    code        Archive first, then email, then the checkpoint

Microsoft Foundry            five Prompt Agents: researcher, writer, illustrator, reviewer, editor
Azure Resource Graph / ARM   read-only, with the app's managed identity
Blob container azbrief       entries/ (articles)  state/ (checkpoint, Admin settings)
```

- **The analysis runs inside App Service.** Foundry hosts only the five Prompt Agents. There is no
  second runtime, no agent framework, and no separate deployment for the agents.
- **The app publishes its own agents.** Model, instructions, tools, and answer schemas belong to an
  agent version in Foundry. The first call of each role publishes the definition of the running app
  version if the project does not have it, and every call names that exact version. Edits made in
  the Foundry portal are replaced; change [`instructions.py`](src/agent/instructions.py) instead.
- **Requests are stateless** (`store=false`), so no conversation with environment data stays in the
  Foundry project.
- **Pictures are drawn, not generated.** The illustrator chooses one of twelve scenes, such as *support
  ends* or *traffic takes a route*, and fills in names, numbers, and dates. A program draws the scene
  ([`src/illustration`](src/illustration/README.md)), as SVG in the Archive and as PNG in mail. Every
  word of a picture is therefore checked like the text, and nothing is misspelled.
- **The reviewer** gives a second opinion where code cannot: whether a picture as a whole says what the
  sources say, whether a command is confirmed by the documentation (otherwise it is withheld), and how
  much an update matters to a subscriber's role.
- **The editor** reads the finished report, pictures included, only for its language. Its findings give a
  score from 0 to 100 in the log (`language_reviewed`). In a comparison of 20 reports, new writing rules
  and this step cut the sentences a Korean reader stumbles over from 3.7 to 1.2 per report.
- **Checks are code, not a second opinion.** A research result goes back once when a group of affected
  resources is empty or covers only part of them. A number, date, link, or resource name that does not
  appear in the sources sends the draft back once; what is still unsupported is removed.

One update usually takes one and a half to three minutes and 50,000 to 200,000 input tokens, about half
of them cached.

## Large environments

The design assumes hundreds of subscriptions and more than 100,000 resources.

- Counts come from `summarize` queries, so they are exact no matter how many resources match.
- Affected resources are grouped by **what happens to them**, for example `Java 11: end of support on
  September 1, 2027`, with the exact size of each group and its split by environment when subscription
  names contain one (`prd`, `stg`, `dev`).
- Below that stands **one list by subscription (workload)** for all groups: name, resources per group, and
  total, so a team finds its line once. Production comes first, then the subscriptions with the most
  resources. A group of up to 12 resources is listed completely, each resource below its subscription.
- The Archive page of an article finds any resource of all groups by subscription or name, downloads the
  list as CSV, and opens the queries in Resource Graph Explorer. Up to 5,000 resources per group are
  stored with the article; the page says so when a group is larger.
- Queries respect the Resource Graph limit of 15 requests per 5 seconds across parallel analyses.

## Quick start

You need Python 3.10 or later, the Azure CLI, a Microsoft Foundry project with a `gpt-6-luna`
deployment of at least 100,000 tokens per minute, **Foundry User** on the Foundry project, and
**Reader** on the subscriptions to inspect.

```powershell
git clone https://github.com/Networkdog/AzBriefEnterprise.git
cd AzBriefEnterprise
python -m venv .venv; & .\.venv\Scripts\Activate.ps1     # source .venv/bin/activate on Linux
pip install -r requirements.txt
Copy-Item .env.example .env
az login --tenant <tenant-id>
```

Set `AZURE_TENANT_ID` and `FOUNDRY_PROJECT_ENDPOINT` in `.env`, then:

```powershell
python -m scripts.test_local list                                 # recent announcements
python -m scripts.test_local environment                          # what the researcher starts from
python -m scripts.test_local analyze --latest                     # explain the newest update
python -m scripts.test_local analyze --from 2026-12-14 --to 2026-12-20
python -m scripts.test_local analyze --id 568586 --environment enterprise
```

`analyze` writes JSON files and one digest page to `out/reports`. It sends no mail and does not touch
the Archive or the checkpoint. `--environment retail|enterprise` uses an invented company instead of
your tenant; the latter has 720 subscriptions and 100,000 resources.

To look at the web pages without any Azure access:

```powershell
python -m scripts.preview_web          # http://127.0.0.1:8765/archive and /admin
```

> The live feed holds about 200 updates. For older dates, `--from`/`--to` also uses the local history
> that `python -m scripts.crawl_azure_updates` creates.

## Deployment

[`infra/appservice/Deploy-AppService.ps1`](infra/appservice/Deploy-AppService.ps1) and
[`deploy-appservice.sh`](infra/appservice/deploy-appservice.sh) read one configuration file and
deploy everything: the Bicep template, the package, and, if missing, the Foundry project and the
model deployment. Running them again is safe. The operator needs **Contributor**; the scripts print the
role assignments as commands for an administrator and run them only when asked to.

```powershell
az login
Copy-Item infra/appservice/deploy.config.example.json infra/appservice/deploy.config.json
# edit deploy.config.json, see below
./infra/appservice/Deploy-AppService.ps1 -WhatIfPreview      # show the changes (creates a missing resource group)
./infra/appservice/Deploy-AppService.ps1
```

| Situation | Configuration |
|---|---|
| **KT shared environment** | The example file is complete. Build the kit with `Build-Package.ps1 -IncludeDeployKit` and follow [CUSTOMER_DEPLOY_KO.md](infra/appservice/CUSTOMER_DEPLOY_KO.md); the customer needs only the Azure CLI |
| **Existing shared resources** | Set `appServicePlan` (Linux, Basic or higher), `storageAccount`, and `foundryEndpoint`, plus the subnets when the resources are private |
| **New, standalone** | Leave the shared resource fields empty; plan and Storage Account are created. Add `-AssignRoleAssignments` if you may assign roles |

The Foundry **account** must exist. Everything else about Foundry is handled for you.

What is created: a Linux web app (`PYTHON|3.12`, HTTPS only, FTPS and basic publishing off), a
user-assigned managed identity, the triggered WebJob inside the package, optional private endpoints,
and a dedicated Key Vault only when secrets are used.

The scripts report success only after the new version has really started. After that, assign the
[permissions](#permissions), restart the app, open `/admin`, and select **Run diagnostics**. It
verifies every connection and publishes the agents.

**GitHub Actions.** [`deploy-appservice.yml`](.github/workflows/deploy-appservice.yml) tests, packages,
and deploys every push to `main` with OIDC. It updates code only. Follow the
[one-time setup](.github/workflows/README.md) to select the subscription and existing web app.
For a manual deployment, run **Actions → Deploy to App Service → Run workflow** on `main`.

**Development foundation.** [`scripts/provision_appservice_platform.ps1`](scripts/provision_appservice_platform.ps1)
creates the VNet, plan, private Storage Account, and private endpoints that a customer platform team
would own, and writes a matching `deploy.config.json`.

## Permissions

One user-assigned managed identity serves the web app and the WebJob. No other identity is involved.

| Role | Scope | Used for |
|---|---|---|
| **Reader** | Target subscriptions, or the management group above them | Resource Graph and ARM. Articles describe only what this identity can read |
| **Foundry User** (formerly Azure AI User) | Foundry project. On the account it would include the projects of other applications | Publishing and calling the agents |
| **Storage Blob Data Contributor** | Container `azbrief` | Archive, checkpoint, Admin settings |
| **Mail.Send** (Microsoft Graph application permission) | Tenant, optionally limited to the sender mailbox | Direct mail without a Logic App |
| **Key Vault Secrets User** | Dedicated vault | Only when Key Vault references are used |
| **Cost Management Reader** | Target subscriptions | Optional; actual cost of affected resources |

The person who deploys needs no Foundry data permission, because the app publishes its own agents.

## Networking

| Setting (`deploy.config.json`) | Effect |
|---|---|
| `vnetIntegrationSubnetId` | Outbound VNet integration to reach private endpoints of Storage, Key Vault, and Foundry |
| `vnetRouteAllEnabled` | `true` (default) also sends internet traffic through the VNet and its firewall. `false` lets it leave directly from App Service, except in KT |
| `webAppPublicNetworkAccess`, `allowedIpCidrs` | Inbound access: disabled, or enabled for listed addresses only |
| `privateEndpointSubnetId`, `enableWebAppPrivateEndpoint` | Inbound private endpoint of the site |

The app calls Azure Resource Manager, Resource Graph, Foundry, Blob Storage, Microsoft Entra ID,
`www.microsoft.com` (feed), `learn.microsoft.com`, and the hosts that announcements link to.
[NETWORK_REQUIREMENTS.md](infra/NETWORK_REQUIREMENTS.md) lists the names, ports, and DNS zones. Allow
them on the firewall before the first run; the diagnostics name every site that does not answer.

## Operation

**Schedule.** `scheduleCronExpression` (default `0 2 * * *`, UTC) is the protected schedule. Further
daily times are added under **Admin → Schedules**. The WebJob starts every five minutes and only
claims a due time, protected by a lease, so overlapping starts cannot run the same digest twice. A time
missed while the app was down is made up as soon as it is back. A run that a restart cut off starts
again within 20 minutes, twice at most.

**A run.** It selects the updates announced since the checkpoint, explains `MAX_CONCURRENT_ANALYSES` of
them at a time, stores each article in the Archive, sends one digest per publication week and
recipient, and then moves the checkpoint. The first run looks back 24 hours. An announcement whose text
changes later, for example when a preview becomes generally available or a retirement is postponed,
counts as news of that day.

| Status | Meaning |
|---|---|
| `completed` | Every selected update was explained and every requested mail was accepted |
| `partial` | Some updates or deliveries failed or were postponed. The reasons are listed under **Issues** |
| `failed` | The run stopped. The checkpoint did not move past unprocessed updates |

- An update that fails on its own is listed in the digest with a link to the announcement. After three
  failures in a row the run stops, and the next run retries those updates.
- If an article cannot be stored in the Archive, neither the mail nor the checkpoint proceeds.
- The checkpoint only moves over a complete sequence of processed updates and never backwards. The feed
  lists the latest 200 announcements; after a longer pause the older ones come from the release API.
- `RUN_TIME_BUDGET_S` (11 hours) postpones the rest before the platform would interrupt the process.

**Mail.** With `MAIL_ENABLED=true` the app sends through Microsoft Graph with its managed identity, or
through the shared Logic App when `MAIL_LOGIC_APP_URL` is set. See [infra/logicapp/README.md](infra/logicapp/README.md)
for the relay, including the Office 365 Outlook variant. With mail disabled the digest is logged only.
GitHub Actions deploys code, not the relay. For a relay deployment, set `mailLogicAppSecretName`
to the callback secret in the app's own vault. Verify the trigger and the sender connection separately.

**Pictures in mail** travel with the message, because Outlook and Gmail show neither SVG nor images that
they would have to load. An older relay workflow drops them. The app asks the relay whether it passes
images on, and describes the pictures in words until the workflow from
[infra/logicapp](infra/logicapp/README.md) is deployed again. The diagnostics report it under **Mail**.
A mailbox takes 150 MB in five minutes, so a digest with many pictures reaches its first hundred readers
within about ten minutes; the app waits as long as Microsoft Graph asks it to.

**Digest.** The front page is laid out like that of a newspaper. The line below the name tells how many
updates there are, how many ask for action, and the first deadline. The most important update leads, the
others that ask for action follow across the page, and the rest stands in columns, each with the resources
concerned. What lies outside the work of a subscriber is never left out, but folded into one line at the
end of the front page, with a hint when someone has to act.

Every headline scrolls to its report further down in the same mail. A report opens with a band that carries
its number, red when someone has to act, and closes with a line that names it and leads back to the front
page. The reports of folded updates come last. A mail prints 30 reports and, beyond that, those with an
action; the others link to the Archive. The layout follows the pane of the mail app, from one column on a
phone to three within 828 pixels. Gmail cuts a message off at about 102 KB, which is after some four reports;
the rest appears, and its headlines work, once the reader opens the entire message.

In the new Outlook and in other mail apps that support it, a reader can open the summary of a folded update and
further subscriptions in place, sees what a rating means when the mouse rests on it, and the first pictures move
for a few seconds. All of this is extra: classic Outlook shows the same mail without it, and nothing is missing.

Mail and Archive share one look: ink on white, dark red for what is urgent and for links, and only Noto
Sans KR or Apple SD Gothic Neo (Noto Sans JP for Japanese). Malgun Gothic stands in on a Windows device that
has neither.

**Logs.** JSON logs go to the App Service log stream and, with `OTEL_ENABLED=true`, to Application
Insights. Every event of one analysis carries the same `trace_id`; `analysis_complete` reports
duration, tokens, documents, and queries. Contents of prompts and resources are not logged.

## Admin console and diagnostics

`/admin` offers configuration status, manual runs (checkpoint, date range, newest N, one ID or URL),
schedules, the organization profile, subscribers, administrators, and recent updates. Manual runs
send mail only when selected and never move the scheduled checkpoint.

**Organization profile.** Describe in a few sentences what the organization runs on Azure, which
workloads are critical, and which rules apply. The writer uses it to explain what an update means for
the business. It is optional and limited to 4,000 characters.

**Sign-in** is either `entra` (App Service authentication plus an allow-list) or `password` (built-in
form, default in the KT kit). An empty allow-list denies everyone, and a disabled console answers 404.

**Run diagnostics** calls every dependency with the app's identity and reports status, error code,
request ID, and a hint:

| Group | Checks |
|---|---|
| Managed identity | A token for each service |
| Microsoft Foundry | The five agents match this version (missing or outdated ones are published), and every model deployment gives a short answer |
| Azure environment | Number of readable subscriptions and visible resources |
| Storage, Key Vault | Read, write, and list access; every referenced secret |
| Mail, network | Logic App trigger or `Mail.Send`, and whether pictures can be drawn and passed on; the Azure Updates feed and every public site the app reads |

A passed configuration check only means that a setting exists. Use the diagnostics to find out whether
it works, and **Manual runs → View → Issues** to see why a run failed.

## Archive

`/archive` lists, searches, and filters all articles. Each analysis is one immutable blob
(`entries/<id>.json`) with its search data in the blob metadata; analyzing an update again adds a
version. Articles from the previous report format are converted when they are read.

The Archive holds the shared article. Translations, scope-limited editions, and role ratings of
subscribers are never stored. With `entra` sign-in, readers are listed in `ARCHIVE_ALLOWED_PRINCIPALS`;
administrators can always read.

## Subscribers

Manage them under **Admin → Subscribers** or in the `SUBSCRIBERS` setting:

```json
[{"email": "infra@co.com", "name": "Alice", "role": "AKS and networking", "language": "en",
  "management_groups": [], "subscriptions": ["<id>"], "resource_groups": [],
  "focus_services": ["AKS", "Front Door"], "alert_level": "important_and_above"}]
```

| Field | Effect |
|---|---|
| `language` | The article is translated once per language. `ko`, `en`, and `ja` have their own writing rules |
| `role`, `focus_services` | Each update is rated for this responsibility. What matters to it comes first, with one sentence on why. What lies outside it is folded to its title and explained last, never removed |
| `management_groups`, `subscriptions`, `resource_groups` | Resources outside the scope are removed, counts are queried again, and the shared Archive is not linked |
| `alert_level` | `all`, `important_and_above`, or `critical_only` (an action or high impact) |

**Adding a language:** register it in [`src/i18n/__init__.py`](src/i18n/__init__.py). Labels in
`src/i18n/labels/<code>.py` and writing rules in `src/agent/instructions.py` are optional. Missing
labels come from the language named in `fallback`, which is Korean unless you set it to `en`.

## Configuration

`AZURE_TENANT_ID` is the only setting the process needs to start, and `FOUNDRY_PROJECT_ENDPOINT` the only
further one to write articles. On App Service the template sets what the app needs. Put further settings
into `appSettings` of `deploy.config.json`: every deployment replaces all settings of the app, so a value
changed in the portal is lost.

<details>
<summary>All settings</summary>

| Variable | Description | Default |
|---|---|---|
| `AZURE_TENANT_ID` | Microsoft Entra tenant | required |
| `AZURE_CLIENT_ID` | Client ID of the user-assigned managed identity; empty for local `az login` | |
| `AZBRIEF_SUBSCRIPTION_IDS` | Comma-separated subscriptions to inspect; empty means every readable one | |
| `FOUNDRY_PROJECT_ENDPOINT` | `https://<account>.services.ai.azure.com/api/projects/<project>` | |
| `FOUNDRY_MODEL_DEPLOYMENT` | Model deployment the agents use | `gpt-6-luna` |
| `FOUNDRY_WRITING_MODEL_DEPLOYMENT` | Another deployment for the writer and the editor only. A larger model such as `gpt-6.1-terra` writes more naturally and made fewer factual errors in our comparison, for about USD 0.05 more per report. It also needs at least 100,000 tokens per minute | |
| `FOUNDRY_AGENT_TIMEOUT_S` | Timeout of one agent request | `300` |
| `MAX_CONCURRENT_ANALYSES` | Updates analyzed at the same time; lower it for a small token quota | `3` |
| `RUN_TIME_BUDGET_S` | Time limit of one run; `0` disables it | `39600` |
| `ORGANIZATION_PROFILE` | Default organization profile | |
| `REPORT_LANGUAGE` | Language of the Archive and default for subscribers | `ko` |
| `SUBSCRIBERS` | Subscribers as JSON | |
| `SCHEDULE_CRON_EXPRESSION` | Protected schedule, UTC | `0 2 * * *` |
| `SCHEDULE_DISPATCH_ENABLED` | The WebJob only runs due schedules | `true` on App Service |
| `ADMIN_CONFIGURATION_SOURCE` | `managed` (editable in Admin) or `environment` (settings only) | `managed` |
| `AUTOMATIC_RUN_TIMES_UTC` | Extra times in `environment` mode, e.g. `["14:30"]` | `[]` |
| `CHECKPOINT_BLOB_URL`, `ADMIN_CONFIG_BLOB_URL`, `ARCHIVE_BLOB_CONTAINER_URL` | Durable state in Blob Storage | |
| `CHECKPOINT_FILE_PATH`, `ARCHIVE_FILE_PATH` | Local files for development | |
| `ARCHIVE_BASE_URL` | Base address of Archive links in mail | |
| `ADMIN_UI_ENABLED`, `ARCHIVE_UI_ENABLED` | Serve `/admin` and `/archive` | `false` |
| `AUTH_PROVIDER` | `entra` or `password` | `entra` |
| `ADMIN_ALLOWED_PRINCIPALS`, `ARCHIVE_ALLOWED_PRINCIPALS` | Allowed UPNs, object IDs, or (Archive) group IDs | |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `ADMIN_PASSWORD` | Built-in sign-in; the password can be a Key Vault reference | `admin` |
| `AUTH_SESSION_HOURS` | Lifetime of a built-in session | `8` |
| `API_KEY` | Key for `/api/analyze`, which is disabled without one. Prefer a Key Vault reference | |
| `MAIL_ENABLED` | Send mail instead of logging it | `false` |
| `EMAIL_SENDER_ADDRESS`, `EMAIL_RECIPIENT_ADDRESS` | Sender mailbox and default recipient | |
| `MAIL_LOGIC_APP_URL`, `MAIL_LOGIC_APP_AUDIENCE` | Shared Logic App relay | |
| `LOG_LEVEL`, `LOG_FILE_ENABLED` | Logging | `INFO`, `true` |
| `OTEL_ENABLED`, `APPLICATIONINSIGHTS_CONNECTION_STRING` | Export to Application Insights | `false` |

</details>

## API

```http
POST /api/analyze
X-API-Key: <key>
Content-Type: application/json

{"update_url": "https://azure.microsoft.com/updates?id=568586", "send_email": false}
```

The endpoint is disabled until `API_KEY` is configured; the Admin console runs the same analysis after a
sign-in. The article is stored in the Archive before the response is sent:

```json
{"status": "success", "update_id": "568586", "headline": "...", "summary": "...",
 "is_relevant": true, "relevance": "relevant", "affected_resources_count": 2, "action_count": 1,
 "email_sent": false, "archive_id": "...", "archive_url": "..."}
```

An analysis usually takes one and a half to three minutes. App Service closes a request after 230
seconds; the analysis continues even then, and its article appears in the Archive. `GET /health` reports
whether the process is ready. `/api/admin/*` and `/api/archive/*` serve the pages and require a session.

## Development

```powershell
python -m pytest tests -o "addopts=" -x                 # unit tests, no Azure access
python -c "import src, src.main, src.scheduler"         # must pass before a commit
python -m scripts.test_local analyze --latest 5 --judge # real articles with scores
python -m scripts.preview_email                         # digest over sample articles
node tests/browser/check_layout.mjs                     # pages at five widths, needs preview_web
az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/azuredeploy.json
```

`--judge` lets the reviewer agent score each article for accuracy, understandability for newcomers,
insight into the environment, pictures, focus, and actions, and the editor its language. Read the articles
as well; a score is a hint. `python -m scripts.test_local language <folder>` scores the language of reports
written earlier, on request by a larger model (`--judge-model`).

| Directory | Content |
|---|---|
| [`src/agent`](src/agent/README.md) | Pipeline: documents, research, writing, checks, illustration, agents, instructions |
| [`src/illustration`](src/illustration/README.md) | Scenes: what a picture says, how it is drawn, and how it becomes a PNG |
| [`src/services`](src/services/README.md), [`src/rss`](src/rss/README.md) | Resource Graph, ARM, cost, Microsoft Learn, Blob stores, feed |
| `src/orchestrator.py`, `src/delivery.py`, `src/scheduler.py` | Runs, editions per recipient, WebJob entry point |
| `src/report_html.py`, [`src/email`](src/email/README.md) | Article rendering for web and mail, digest, transports |
| [`src/archive`](src/archive/README.md), [`src/admin`](src/admin/README.md), [`src/ui`](src/ui/README.md) | Pages and their APIs |
| [`src/i18n`](src/i18n/README.md) | Languages and labels |
| [`infra`](infra/README.md), [`infra/appservice`](infra/appservice/README.md), [`infra/logicapp`](infra/logicapp/README.md) | Bicep, deployment kit, startup and WebJob, mail relay |
| [`scripts`](scripts/README.md), [`tests`](tests/README.md) | Tools and tests |

Contributor rules are in [`.github/copilot-instructions.md`](.github/copilot-instructions.md).

## Upgrading from the Hosted Agent version

Earlier versions ran the analysis in a Foundry Hosted Agent with five Prompt Agents.

1. Deploy as before with the existing `deploy.config.json`. The keys `foundryAgentName` and
   `foundryAgentVersion` are ignored; `foundryModelDeployment` defaults to `gpt-6-luna`. If only the
   code is deployed, set the app setting `FOUNDRY_MODEL_DEPLOYMENT` when the deployment has another name.
   Earlier kits created that deployment with a capacity of 50; raise it to at least 100.
2. Assign **Reader** on the target subscriptions to the **web app identity**. It was previously held by
   the Hosted Agent identity.
3. Run the diagnostics.
4. Clean up in the Foundry project: the agents `azbrief-analysis-hosted`, `azbrief-coordinator`,
   `azbrief-resource-graph`, `azbrief-azure-api`, `azbrief-report-writer`, `azbrief-quality-reviewer`, and
   the role assignments of the Hosted Agent identity.

Existing Archive entries remain readable. Without `AZBRIEF_SUBSCRIPTION_IDS` all readable subscriptions
are now inspected; `AZURE_SUBSCRIPTION_ID` has no effect. The response of `/api/analyze` no longer
contains `relevance_reason` and `recommendations_count`. After an organization profile has been saved,
an older version can no longer read `state/admin-config.json`.

## Troubleshooting

| Symptom | Cause and remedy |
|---|---|
| Articles say that nothing relates to us | The identity cannot read the subscriptions. Check **Azure environment** in the diagnostics |
| Foundry checks answer 403 | **Foundry User** is missing on the Foundry project, or the assignment is less than ten minutes old |
| Foundry checks answer 404 | Wrong project endpoint, or the deployment in `FOUNDRY_MODEL_DEPLOYMENT` does not exist |
| Runs are slow or end with 429 | The model deployment has too few tokens per minute. It needs at least 100,000, because a request larger than the limit is always rejected. Beyond that, lower `MAX_CONCURRENT_ANALYSES` or raise the capacity |
| Connections fail although roles are assigned | Private DNS zone not linked to the integrated VNet, a storage firewall, or a public site that the network blocks. The diagnostics tell which |
| The site answers `403 Ip Forbidden` | Add the address in the response header `x-ms-forbidden-ip` to `allowedIpCidrs` and deploy again. Behind a proxy it can differ from the address that IP services report |
| `/admin` answers 404 | The console is disabled, or `entra` sign-in has no client ID or allow-list |
| Sign-in or `/api/analyze` answers 503 and names a Key Vault reference | **Key Vault Secrets User** is missing, or the references were not refreshed after the role was assigned. A restart does not read them again: `az rest --method post --url "https://management.azure.com/<web app resource ID>/config/configreferences/appsettings/refresh?api-version=2023-12-01"` |
| The digest never starts | Always On is off, the WebJob is stopped, or `WEBSITE_SKIP_RUNNING_KUDUAGENT` is not `false` |
| Mail is only logged | `MAIL_ENABLED` is `false`, or sender and recipients are missing |
| Mail describes pictures in words | The relay workflow is older than the app, or the package has no renderer. **Pictures in mail** in the diagnostics tells which |
| The same updates are processed twice | A run stopped before the checkpoint moved. This is intended; no update is skipped |

## License

MIT, see [LICENSE](LICENSE).
