"""The pipeline from an announcement to a finished report, with the agents replaced."""

import json

import pytest

from scripts.offline_graph import OfflineResourceGraph
from src.agent.analyzer import UpdateAnalyzer
from src.agent.foundry import FoundryAgentError
from src.config import Subscriber

BASE = "https://learn.microsoft.com/en-us/azure"
SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
KQL = (
    "Resources | where type =~ 'microsoft.storage/storageaccounts' "
    "| project id, name, type, resourceGroup, subscriptionId, location, "
    "minimumTls = tostring(properties.minimumTlsVersion)"
)
COMMAND = "az storage account update -n stlegacy -g rg-order --min-tls-version TLS1_2"


def _graph() -> OfflineResourceGraph:
    account = {
        "id": f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-order/providers/"
        "Microsoft.Storage/storageAccounts/stlegacy",
        "name": "stlegacy",
        "type": "microsoft.storage/storageaccounts",
        "resourceGroup": "rg-order",
        "subscriptionId": SUBSCRIPTION,
        "location": "koreacentral",
        "properties": {"minimumTlsVersion": "TLS1_0"},
    }
    owner = {
        "id": f"/subscriptions/{SUBSCRIPTION}",
        "name": "prod-order",
        "type": "microsoft.resources/subscriptions",
        "subscriptionId": SUBSCRIPTION,
    }
    return OfflineResourceGraph({"Resources": [account], "ResourceContainers": [owner]})


def _notes() -> str:
    return json.dumps(
        {
            "documents": ["D1"],
            "relevance": "relevant",
            "findings": [{"statement": "stlegacy allows TLS 1.0", "evidence": ["Q1"]}],
            "impact_groups": [
                {"label": "TLS 1.0 허용", "query": "Q1", "column": "", "values": [], "resources": 1}
            ],
            "unknowns": [],
        }
    )


def _draft(command: str = "", **changes) -> str:
    draft = {
        "headline": "Storage가 TLS 1.0 연결을 받지 않습니다",
        "summary": "2027년 2월 1일부터 TLS 1.0 클라이언트는 접속하지 못합니다.",
        "body": "### 연결이 거부됩니다\n\n"
        + "Storage는 [2027년 2월 1일부터](D1) TLS 1.0 연결을 거부합니다. " * 6
        + "\n\n### 클라이언트를 먼저 바꿉니다\n\n"
        + "오래된 라이브러리는 TLS 1.2를 협상하지 못합니다. " * 8,
        "figures": [],
        "environment": "`prod-order / stlegacy`가 TLS 1.0을 허용합니다.",
        "actions": [
            {
                "task": "최소 TLS 버전을 1.2로 올립니다.",
                "why": "",
                "deadline": "2027-02-01",
                "targets": ["G1"],
                "steps": ["클라이언트 버전을 확인합니다."],
                "command": command,
                "caution": "",
                "rollback": "",
                "document": "D1",
            }
        ],
        "open_questions": [],
        "references": [{"document": "D1", "note": "종료 일정"}],
        "category": "retirement",
        "importance": "high",
        "impact_level": "high",
        "effective_date": "2027-02-01",
    }
    return json.dumps({**draft, **changes}, ensure_ascii=False)


@pytest.fixture
def build(fakes, monkeypatch):
    """Analyzer over one page and one storage account, with scripted agent answers."""
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")

    def _build(**answers):
        agents = fakes.Agents(**answers)
        agents.tool_calls = [("query_resources", json.dumps({"purpose": "tls", "kql": KQL}))]
        page = {
            "content": "# TLS\n\nTLS 1.0 support ends on February 1, 2027. "
            "Storage accounts have a minimum TLS version that clients must meet."
        }

        async def organization() -> str:
            return "결제 시스템은 PCI DSS 심사를 받습니다."

        analyzer = UpdateAnalyzer(
            organization=organization,
            agents=agents,
            learn=fakes.Learn({f"{BASE}/storage/tls": page}),
            graph=_graph(),
        )
        return analyzer, agents

    return _build


@pytest.mark.asyncio
async def test_documents_and_environment_reach_the_writer_and_become_a_report(
    build, factory
) -> None:
    analyzer, agents = build(researcher=[_notes()], writer=[_draft()])
    report = await analyzer.analyze_update(factory.update())

    assert [role for role, _ in agents.prompts] == ["researcher", "writer"]
    assert agents.corrections == [""]
    research_prompt, writing_prompt = (prompt for _, prompt in agents.prompts)
    assert "TLS 1.0 support ends on February 1, 2027." in research_prompt
    assert "PCI DSS" in research_prompt and "PCI DSS" in writing_prompt
    assert "Storage accounts have a minimum TLS version" in writing_prompt
    assert '"minimumTls":"TLS1_0"' in agents.tool_outputs[0]
    assert "[G1] TLS 1.0 허용: 1 resource(s) in 1 subscription(s)" in writing_prompt

    group = report.impact_groups[0]
    assert [item.display_name for item in group.resources] == ["prod-order / stlegacy"]
    assert report.references[0].url == f"{BASE}/storage/tls"
    assert report.trace_id


@pytest.mark.asyncio
async def test_a_draft_with_problems_is_corrected_once(build, factory) -> None:
    wrong = _draft(summary="2029년 9월부터 접속하지 못합니다.")
    analyzer, agents = build(researcher=[_notes()], writer=[wrong, _draft()])
    report = await analyzer.analyze_update(factory.update())

    correction = agents.prompts[-1][1]
    assert "The date 2029-09 does not appear in the sources" in correction
    assert report.summary.startswith("2027년 2월 1일")

    analyzer, agents = build(researcher=[_notes()], writer=[wrong, wrong])
    report = await analyzer.analyze_update(factory.update())
    assert [role for role, _ in agents.prompts] == ["researcher", "writer", "writer"]
    assert "2029-09" in report.open_questions[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("verdict", "command", "withheld"),
    [
        ('{"approved": true, "reason": "documented"}', COMMAND, False),
        ('{"approved": false, "reason": "wrong flag"}', "", True),
        ("not json", "", True),
    ],
)
async def test_a_command_is_shown_only_after_an_independent_approval(
    build, factory, verdict, command, withheld
) -> None:
    analyzer, _ = build(researcher=[_notes()], writer=[_draft(COMMAND)], reviewer=[verdict])
    action = (await analyzer.analyze_update(factory.update())).actions[0]
    assert (action.command, action.command_withheld) == (command, withheld)


@pytest.mark.asyncio
async def test_an_answer_outside_of_the_schema_fails_the_update(build, factory) -> None:
    analyzer, _ = build(researcher=["I could not decide."], writer=[])
    with pytest.raises(FoundryAgentError, match="researcher agent returned an answer outside"):
        await analyzer.analyze_update(factory.update())


@pytest.mark.asyncio
async def test_role_ratings_are_batched_and_malformed_entries_are_ignored(build, factory) -> None:
    answer = json.dumps(
        {
            "ratings": [
                {"id": "0", "level": "high", "note": "런타임을 올릴 일정을 정합니다."},
                {"id": "1", "level": "critical", "note": "unknown level"},
                {"id": "7", "level": "low", "note": "unknown update"},
            ]
        }
    )
    analyzer, agents = build(reviewer=[answer])
    reports = [factory.report("1"), factory.report("2")]
    security = Subscriber(email="a@example.com", name="A", role="Security")

    ratings = await analyzer.rate_for_role(reports, security)

    assert {key: rating.level for key, rating in ratings.items()} == {"1": "high"}
    assert len(agents.prompts) == 1
    assert await analyzer.rate_for_role(reports, Subscriber(email="b@example.com", name="B")) == {}
