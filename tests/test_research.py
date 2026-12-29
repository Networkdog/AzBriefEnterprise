"""The researcher's tools return correctable text and impact groups with exact counts."""

import json

import pytest

from scripts.offline_graph import OfflineResourceGraph
from src.agent.documents import DocumentLibrary
from src.agent.research import (
    MAX_STORED_RESOURCES,
    SAMPLE_ROWS,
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


def _apps() -> OfflineResourceGraph:
    """A Linux app next to a Windows app, whose runtime only AppServiceResources shows."""
    owner = "00000000-0000-4000-8000-000000000001"
    common = {"resourceGroup": "rg", "subscriptionId": owner, "location": "koreacentral"}
    prefix = f"/subscriptions/{owner}/resourceGroups/rg/providers/Microsoft.Web/sites"
    sites, settings = [], []
    for name, kind, linux, windows in (
        ("func-linux", "functionapp,linux", "Java|17", None),
        ("func-windows", "functionapp", "", "1.8"),
    ):
        site = {**common, "id": f"{prefix}/{name}", "name": name, "type": "microsoft.web/sites"}
        properties = {"sku": "Dynamic", "siteConfig": {"linuxFxVersion": linux}}
        sites.append({**site, "kind": kind, "properties": properties})
        settings.append(
            {
                **site,
                "id": f"{prefix}/{name}/config/web",
                "type": "microsoft.web/sites/config",
                "properties": {"JavaVersion": windows, "MinTlsVersion": "1.2"},
            }
        )
    containers = [
        {"type": "microsoft.resources/subscriptions", "name": "sub-app", "subscriptionId": owner}
    ]
    return OfflineResourceGraph(
        {"Resources": sites, "AppServiceResources": settings, "ResourceContainers": containers}
    )


def _choice(query: str, resources: int, column: str = "", *values: str) -> ImpactSelection:
    return ImpactSelection(
        label=f"Group {query}", query=query, column=column, values=values, resources=resources
    )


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
    assert '{"runtime":"java11","resources":1200}' in shown
    assert f"First {SAMPLE_ROWS} rows:" in shown and shown.count("site-") == SAMPLE_ROWS

    java11, java17 = await session.impact_groups(
        _notes(
            _choice("Q1", 1200, "runtime", "java11"),
            _choice("Q1", 1200, "runtime", "java17"),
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

    notes = _notes(_choice("Q1", 1), _choice("Q9", 1))
    assert await session.impact_groups(notes) == []
    assert notes.unknowns[-1] == "Which resources are concerned: Group Q9"


@pytest.mark.asyncio
async def test_empty_values_are_shown_because_unknown_is_not_unaffected(fakes) -> None:
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), _apps(), costs=None)

    async def ask(kql: str) -> str:
        return await session.call("query_resources", json.dumps({"purpose": "x", "kql": kql}))

    runtime = "runtime = tostring(properties.siteConfig.linuxFxVersion)"
    assert '{"runtime":"","count_":1}' in await ask(f"Resources | summarize count() by {runtime}")
    rows = await ask(f"Resources | project id, name, {runtime}, java = properties.javaVersion")
    assert "No value: runtime in 1 of 2 rows, java in every row." in rows

    schema = json.dumps({"resource_type": "Microsoft.Web/sites", "keyword": ""})
    paths = await session.call("sample_schema", schema)
    assert "AppServiceResources, type microsoft.web/sites/config" in paths
    assert "properties.JavaVersion: 1.8" in paths
    keyword = json.dumps({"resource_type": "Microsoft.Web/sites", "keyword": "java"})
    assert "linuxFxVersion: Java|17" in await session.call("sample_schema", keyword)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kql", "note"),
    [
        ("AppServiceResources | project name, java = properties.JavaVersion", "Only Windows apps"),
        ("Resources | project name, fx = properties.siteConfig.linuxFxVersion", "Only Linux apps"),
        ("AppServiceResources | project name, tls = properties.MinTlsVersion", ""),
    ],
)
async def test_a_runtime_query_says_which_half_of_the_apps_it_misses(fakes, kql, note) -> None:
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), _apps(), costs=None)
    shown = await session.call("query_resources", json.dumps({"purpose": "x", "kql": kql}))
    assert "[Q1] 2 row(s)" in shown
    assert note in shown if note else "Note:" not in shown


@pytest.mark.asyncio
async def test_an_answer_that_hides_affected_resources_is_returned_for_correction(fakes) -> None:
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), _apps(), costs=None)
    columns = "project id, name, type, resourceGroup, subscriptionId, location"
    windows = f"AppServiceResources | where properties.JavaVersion == '1.8' | {columns}"
    linux = f"Resources | where properties.siteConfig.linuxFxVersion has 'Java|17' | {columns}"
    wrong = f"Resources | where properties.siteConfig.linuxFxVersion == 'Java 17' | {columns}"
    for kql in (windows, wrong, linux):
        await session.call("query_resources", json.dumps({"purpose": "Java", "kql": kql}))

    async def review(*choices: ImpactSelection) -> str:
        return await session.review(_notes(*choices).model_dump_json())

    assert "no impact group names the resources" in await review()
    assert "cover only part of the apps" in await review(_choice("Q1", 1))
    assert "'Group Q2' contains no resource" in await review(_choice("Q1", 1), _choice("Q2", 1))
    assert "'Group Q3' contains 1 resources, not 7" in await review(_choice("Q3", 7))
    assert await review(_choice("Q1", 1), _choice("Q3", 1)) == ""

    # 고친 답이 집계 결과를 가리키면 처음 답에서 셀 수 있던 묶음을 쓴다.
    kql = "Resources | summarize count() by location"
    await session.call("query_resources", json.dumps({"purpose": "count", "kql": kql}))
    groups = await session.impact_groups(_notes(_choice("Q4", 1)))
    assert [group.label for group in groups] == ["Group Q1", "Group Q3"]


@pytest.mark.asyncio
async def test_a_group_of_app_settings_points_to_the_apps_themselves(fakes) -> None:
    session = ResearchSession(DocumentLibrary(fakes.Learn({})), _apps(), costs=None)
    kql = (
        "AppServiceResources | where isnotempty(properties.JavaVersion) "
        "| extend siteId = tolower(tostring(split(id, '/config/')[0])) "
        "| join kind=inner (Resources | project siteId = tolower(id), "
        "planTier = tostring(properties.sku)) on siteId "
        "| project id, name, type, resourceGroup, subscriptionId, location, planTier"
    )
    await session.call("query_resources", json.dumps({"purpose": "Java", "kql": kql}))
    (group,) = await session.impact_groups(_notes(_choice("Q1", 1)))

    (resource,) = group.resources
    assert resource.display_name == "sub-app / func-windows"
    assert resource.type == "microsoft.web/sites"
    assert resource.id.endswith("/sites/func-windows")
    assert resource.settings == {"planTier": "Dynamic"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("query_resources", {"purpose": "x", "kql": "Resources | frobnicate"}, "The call failed."),
        ("query_resources", {"kql": "Resources"}, "purpose"),
        (
            "query_resources",
            {
                "purpose": "x",
                "kql": "Resources | extend k = tolower(id) | join (Resources | extend k = tolower(id)"
                " | project k, kind) on k",
            },
            "'kind' is the column of the left table",
        ),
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
