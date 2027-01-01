# Agent guidance and codebase map

Read [`.github/copilot-instructions.md`](.github/copilot-instructions.md) before changing this repository. It defines
what an article has to be, the rules of the pipeline, and the checks to run. This file tells you where things are.

If you are in VS Code and work on the Foundry agents, load the `vscode-microsoft-foundry` and `microsoft-foundry` skills
first.

## Before you finish

1. `.venv` is active: `& .\.venv\Scripts\Activate.ps1` or `source .venv/bin/activate`.
2. `python -c "import src, src.main, src.scheduler"` and `python -m pytest tests -o "addopts=" -x` pass.
3. After a Bicep change, `infra/appservice/azuredeploy.json` is compiled again.
4. `README.md`, `README.ko.md`, and the README of the directory describe the new behaviour.

## Where to find what

| Question | Place |
|---|---|
| How does an announcement become an article? | [`src/agent/analyzer.py`](src/agent/analyzer.py), [`src/agent/README.md`](src/agent/README.md) |
| What are the agents told? | [`src/agent/instructions.py`](src/agent/instructions.py): standing instructions and writing rules per language |
| Which documents are read? | [`src/agent/documents.py`](src/agent/documents.py), [`src/services/microsoft_learn.py`](src/services/microsoft_learn.py) |
| How is the environment inspected? | [`src/agent/research.py`](src/agent/research.py) (tools), [`src/agent/environment.py`](src/agent/environment.py) (profile), [`src/services/resource_graph.py`](src/services/resource_graph.py) |
| What is checked without a model? | [`src/agent/checks.py`](src/agent/checks.py) |
| How does an article get its pictures? | [`src/agent/illustrating.py`](src/agent/illustrating.py) (which idea, checks), [`src/illustration/`](src/illustration/README.md) (scenes, drawing, PNG) |
| Who makes sure that it reads naturally? | [`src/agent/editing.py`](src/agent/editing.py) (sentence by sentence, score), writing rules and criteria in [`instructions.py`](src/agent/instructions.py) |
| How are agents published and called? | [`src/agent/foundry.py`](src/agent/foundry.py), [`src/agent/definitions.py`](src/agent/definitions.py) |
| How does a run work? | [`src/orchestrator.py`](src/orchestrator.py), [`src/scheduler.py`](src/scheduler.py), [`src/delivery.py`](src/delivery.py), [`src/services/checkpoint.py`](src/services/checkpoint.py) |
| How does an article look? | [`src/report_html.py`](src/report_html.py) for web and mail, [`src/email/digest.py`](src/email/digest.py), [`src/archive/page.py`](src/archive/page.py), [`src/ui/`](src/ui/README.md) |
| How do pictures travel in a mail? | [`src/email/pictures.py`](src/email/pictures.py), [`src/email/transport.py`](src/email/transport.py) |
| What can a reader open or point at in a mail? | `render_switch()` in [`src/report_html.py`](src/report_html.py), [`interaction.css`](src/email/assets/interaction.css), [`src/illustration/motion.py`](src/illustration/motion.py) |
| How does mail leave? | [`src/email/transport.py`](src/email/transport.py), [`infra/logicapp/`](infra/logicapp/README.md) |
| How is a recipient's edition made? | [`src/delivery.py`](src/delivery.py), [`src/agent/audience.py`](src/agent/audience.py), [`src/agent/scope.py`](src/agent/scope.py) |
| Admin console, sign-in, diagnostics? | [`src/admin/`](src/admin/README.md), [`src/ui/auth.py`](src/ui/auth.py) |
| Languages and labels? | [`src/i18n/`](src/i18n/README.md) |
| Deployment? | [`infra/appservice/`](infra/appservice/README.md), [`scripts/package_appservice.py`](scripts/package_appservice.py), [`.github/workflows/`](.github/workflows/README.md) |
| Try it without Azure? | [`scripts/`](scripts/README.md): invented environments, previews, local analysis |

## Skills in this repository

| Skill | Use it for |
|---|---|
| [`foundry-agent-architecture`](.github/skills/foundry-agent-architecture/SKILL.md) | Agents, tools, publishing, pipeline structure |
| [`report-quality`](.github/skills/report-quality/SKILL.md) | Judging and improving articles |
| [`language-naturalness`](.github/skills/language-naturalness/SKILL.md) | Korean, English, and Japanese phrasing |
| [`kql-resource-graph`](.github/skills/kql-resource-graph/SKILL.md) | Queries, impact groups, large tenants |
| [`azure-service-integration`](.github/skills/azure-service-integration/SKILL.md) | A new data source or research tool |
| [`email-template`](.github/skills/email-template/SKILL.md) | Article rendering, digest, mail transport |
| [`kt-private-deployment`](.github/skills/kt-private-deployment/SKILL.md) | KT environment, customer kit |
