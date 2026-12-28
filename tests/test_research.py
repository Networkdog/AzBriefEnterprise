"""The researcher's tools return correctable text and impact groups with exact counts."""

import json

import pytest

from scripts.offline_graph import OfflineResourceGraph
from src.agent.documents import DocumentLibrary
from src.agent.research import (
    LISTED_ROWS,
    MAX_STORED_RESOURCES,
    ImpactSelection,
    ResearchNotes,
    ResearchSession,
    build_group,
    group_query,
)

SITES = (
    "Resources | where type =~ 'microsoft.web/sites' "
    "| project id, name, type, resourceGroup, subscriptionId, location, runtime = tostring(kind)"
)


def _graph(subscriptions: int, per_subscription: int) -> OfflineResourceGraph:
    """A tenant whose sites alternate between two runtimes."""
    names = [f"sub-{('prd', 'dev')[number % 2]}-app{number:03d}" for number in range(subscriptions)]
    ids = [f"00000000-0000-4000-8000-{number:012d}" for number in range(subscriptions)]
    sites = [
        {
            "id": f"/subscriptions/{ids[owner]}/resourceGroups/rg/providers/Microsoft.Web/sites/"
            f"site-{owner:03d}-{number:03d}",
            "name": f"site-{owner:03d}-{number:03d}",
            "type": "microsoft.web/sites",
            "resourceGroup": "rg",
            "subscriptionId": ids[owner],
            "location": "koreacentral",
            "kind": ("java11", "java17")[number % 2],
        }
        for owner in range(subscriptions)
        for number in range(per_subscription)
    ]
    containers = [
        {
            "type": "microsoft.resources/subscriptions",
            "name": name,
            "subscriptionId": identifier,
            "id": f"/subscriptions/{identifier}",
        }
        for name, identifier in zip(names, ids)
    ]
    return OfflineResourceGraph({"Resources": sites, "ResourceContainers": containers})


def _notes(*choices: ImpactSelection) -> ResearchNotes:
    return ResearchNotes(
        documents=[], relevance="relevant", findings=[], impact_groups=list(choices), unknowns=[]
    )


@pytest.mark.asyncio
async def test_groups_of_a_large_tenant_are_counted_exactly_without_listing_everything(
    fakes,
) -> None:
    graph = _graph(subscriptions=40, per_subscription=60)
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), graph, costs=None)
    shown = await session.call("query_resources", json.dumps({"purpose": "sites", "kql": SITES}))

    # 모델에는 앞부분과 분포만 보여 주지만 전체 개수는 정확하다.
    assert "[Q1] 2400 row(s)" in shown
    assert "java11 x500" in shown
    assert f"First {LISTED_ROWS} rows:" in shown

    java11, java17 = await session.impact_groups(
        _notes(
            ImpactSelection(label="Java 11 종료", query="Q1", column="runtime", values=["java11"]),
            ImpactSelection(label="Java 17 종료", query="Q1", column="runtime", values=["java17"]),
        )
    )

    assert (java11.id, java11.resource_count, java11.subscription_count) == ("G1", 1200, 40)
    assert (java17.id, java17.resource_count) == ("G2", 1200)
    assert {share.resources for share in java11.subscriptions} == {30}
    assert java11.complete and len(java11.resources) == 1200
    assert java11.resources[0].display_name == "sub-dev-app001 / site-001-000"
    assert java11.resources[0].settings == {"runtime": "java11"}
    assert sorted(java11.name_breakdown) == [("dev", 600), ("prd", 600)]


@pytest.mark.asyncio
async def test_a_group_beyond_the_storage_limit_stays_exact_and_says_it_is_incomplete() -> None:
    graph = _graph(subscriptions=4, per_subscription=MAX_STORED_RESOURCES // 4 + 25)
    group = await build_group(graph, "G1", "Sites", await graph.query(SITES))

    assert group.resource_count == MAX_STORED_RESOURCES + 100
    assert len(group.resources) == MAX_STORED_RESOURCES
    assert sum(share.resources for share in group.subscriptions) == group.resource_count
    assert not group.complete


@pytest.mark.asyncio
async def test_aggregated_rows_never_become_an_impact_group(fakes) -> None:
    graph = _graph(subscriptions=2, per_subscription=2)
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), graph, costs=None)
    kql = "Resources | summarize count() by type"
    await session.call("query_resources", json.dumps({"purpose": "types", "kql": kql}))

    choice = ImpactSelection(label="Types", query="Q1", column="", values=[])
    unknown = ImpactSelection(label="Unknown", query="Q9", column="", values=[])
    assert await session.impact_groups(_notes(choice, unknown)) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("query_resources", {"purpose": "x", "kql": "Resources | frobnicate"}, "The call failed."),
        ("query_resources", {"kql": "Resources"}, "purpose"),
        ("sample_schema", {"resource_type": "sites' | x", "keyword": ""}, "must look like"),
        ("delete_resource", {}, "Unknown tool"),
    ],
)
async def test_tool_problems_come_back_as_text(fakes, tool, arguments, expected) -> None:
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), _graph(1, 1), costs=None)
    assert expected in await session.call(tool, json.dumps(arguments))
    assert session.failures == 1


def test_group_query_quotes_values_and_drops_a_trailing_limit() -> None:
    assert group_query("Resources | project name | take 10", "name", ["it's"]) == (
        "Resources | project name\n| where tostring(name) in~ ('it''s')"
    )
    assert group_query("Resources", "name) or (1==1", ["x"]) == "Resources"
