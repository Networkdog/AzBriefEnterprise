---
name: azure-service-integration
description: 'Give AzBrief a new source of information: an Azure API, a Microsoft service, or documentation host. Use when: new service, new data source, new research tool, ARM REST, Azure SDK, Cost Management, Service Health, Advisor, Microsoft Learn, allowed host, credential, dependency.'
---

# New data source

First ask whether the researcher can already get the fact. `query_resources` covers every Resource Graph table
(resources, Advisor, health, policy), `read_arm` every GET below `/subscriptions/` and `/providers/` that `ArmClient`
allows. A new tool costs instructions and attention in every analysis.

## Service class in `src/services`

- Data access only: no interpretation, no text for readers, no import from FastAPI or the pages.
- Create the client on first use with `get_azure_credential()` from `src.config`. Synchronous SDK calls, including token
  requests, run in `asyncio.to_thread`.
- Prefer REST through `ArmClient` or `httpx` over another SDK package. A dependency has to be in `requirements.txt` and
  `pyproject.toml` and needs a Linux wheel for Python 3.12.
- Raise a specific error with the status code. The caller decides whether it is fatal; for a research tool it becomes a
  sentence for the agent.
- Send tokens only to the host they are meant for. Check URLs that come from outside.
- Use `SharedResult` when parallel analyses would ask the same question.

## Make it useful

1. Research tool: see [`foundry-agent-architecture`](../foundry-agent-architecture/SKILL.md#add-a-research-tool).
2. Diagnostics: a run that depends on it needs a probe in
   [`diagnostics.py`](../../../src/admin/diagnostics.py) with a hint that names the missing role or network rule.
3. Role: add it to both READMEs, the deployment scripts, and
   [`CUSTOMER_DEPLOY_KO.md`](../../../infra/appservice/CUSTOMER_DEPLOY_KO.md).
4. Host: add it to [`NETWORK_REQUIREMENTS.md`](../../../infra/NETWORK_REQUIREMENTS.md).
5. Tests with canned responses, one for the failure that matters most. No test calls Azure.

## New documentation host

Add it to `ALLOWED_FETCH_DOMAINS` in [`microsoft_learn.py`](../../../src/services/microsoft_learn.py) only when
announcements link to it regularly and its content is official. Test that the extracted text contains the article and
not the navigation (`tests/test_learn_document_fetch.py`).
