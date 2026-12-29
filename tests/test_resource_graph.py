"""Resource Graph queries: paging, exact totals, scope, and names of subscriptions."""

from types import SimpleNamespace

import pytest
from azure.core.exceptions import HttpResponseError, ServiceResponseError

import src.services.resource_graph as module
from src.agent.scope import AnalysisScope, analysis_scope_context
from src.config import get_settings
from src.services.resource_graph import QueryRejected, ResourceGraphService, apply_scope

ORDER = "11111111-1111-4111-8111-111111111111"
SHOP = "22222222-2222-4222-8222-222222222222"


class _Arm:
    async def subscriptions(self):
        return [{"id": ORDER.upper(), "name": "prod-order"}, {"id": SHOP, "name": "prod-shop"}]


@pytest.fixture
def graph(monkeypatch):
    """Service over a fake client that holds ``count`` rows and serves pages of 1,000."""
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    get_settings.cache_clear()

    def build(count: int):
        requests = []

        def resources(request):
            requests.append(request)
            start = int(request.options.skip_token or 0)
            end = min(start + request.options.top, count)
            return SimpleNamespace(
                data=[{"name": f"r{n}", "subscriptionId": ORDER} for n in range(start, end)],
                total_records=count,
                skip_token=str(end) if end < count else None,
            )

        service = ResourceGraphService(_Arm())
        service._client = SimpleNamespace(resources=resources)
        return service, requests

    return build


@pytest.mark.asyncio
async def test_a_large_result_is_counted_exactly_and_fetched_up_to_the_limit(graph) -> None:
    service, requests = graph(12_345)
    first = await service.query("Resources | project name")
    assert (len(first.rows), first.total, first.truncated, len(requests)) == (1000, 12_345, True, 1)
    assert first.rows[0]["subscriptionName"] == "prod-order"

    more = await service.query("Resources | project name", max_rows=2_500)
    assert [item.options.top for item in requests[1:]] == [1000, 1000, 500]
    assert len(more.rows) == 2_500


@pytest.mark.asyncio
async def test_the_scope_of_a_reader_limits_the_request(graph) -> None:
    service, requests = graph(1)
    await service.query("Resources | project name")
    with analysis_scope_context(AnalysisScope(subscriptions=(ORDER,))):
        await service.query("Resources | project name")
    with analysis_scope_context(AnalysisScope(management_groups=("mg-shop",))):
        await service.query("Resources | project name")

    assert [item.subscriptions for item in requests] == [None, [ORDER], None]
    assert [item.management_groups for item in requests] == [None, None, ["mg-shop"]]


@pytest.mark.asyncio
async def test_only_configured_target_subscriptions_limit_every_query(graph, monkeypatch) -> None:
    # 배포가 넣는 호스팅 구독(AZURE_SUBSCRIPTION_ID)이 조사 범위를 좁히면 안 된다.
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", ORDER)
    get_settings.cache_clear()
    service, requests = graph(1)
    await service.query("Resources | project name")
    assert requests[0].subscriptions is None

    monkeypatch.setenv("AZBRIEF_SUBSCRIPTION_IDS", f"{ORDER}, {SHOP}")
    get_settings.cache_clear()
    service, requests = graph(1)
    await service.query("Resources | project name")
    assert requests[0].subscriptions == [ORDER, SHOP]


@pytest.mark.asyncio
async def test_requests_are_spaced_to_stay_below_the_service_limit(graph, monkeypatch) -> None:
    service, requests = graph(13_000)
    waits = []

    async def sleep(delay: float) -> None:
        waits.append(delay)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    await service.query("Resources", max_rows=13_000)
    assert len(requests) == 13
    assert len(waits) == 1 and 0 < waits[0] <= 5


def test_resource_group_scopes_become_filters_right_after_the_table() -> None:
    scope = AnalysisScope(resource_groups=("rg-a", f"/subscriptions/{SHOP}/resourceGroups/rg-b"))
    scoped = apply_scope("Resources | where name has 'x | y'", scope)
    assert scoped.startswith("Resources\n| where (resourceGroup in~ ('rg-a') or (subscriptionId =~")
    assert scoped.endswith("| where name has 'x | y'")


def test_a_joined_table_is_scoped_as_well_and_union_is_refused() -> None:
    scope = AnalysisScope(resource_groups=("rg-a",))
    inside = "| where (resourceGroup in~ ('rg-a'))"
    joined = apply_scope("Resources | join kind=inner (AppServiceResources | take 1) on id", scope)
    assert joined.startswith(f"Resources\n{inside} | join")
    beside = "((resourceGroup in~ ('rg-a'))) or isempty(resourceGroup)"
    assert f"(AppServiceResources\n| where {beside}  | take 1)" in joined

    for refused in ("Resources | union Resources", "Resources | join Resources on id"):
        with pytest.raises(ValueError, match="cannot contain union"):
            apply_scope(refused, scope)
    assert "union" in apply_scope("Resources | where name has 'union'", scope)
    # Subscriptions have no resource group, so the filter would remove them and the join find nothing.
    with pytest.raises(ValueError, match="Start with the resources"):
        apply_scope("ResourceContainers | join kind=inner (Resources) on subscriptionId", scope)


@pytest.mark.asyncio
@pytest.mark.parametrize(("failures", "succeeds"), [(2, True), (3, False)])
async def test_a_lost_connection_is_tried_again(graph, failures, succeeds) -> None:
    service, requests = graph(1)
    answer, lost = service._client.resources, [ServiceResponseError("reset")] * failures

    def resources(request):
        if lost:
            raise lost.pop()
        return answer(request)

    service._client.resources = resources
    if succeeds:
        assert (await service.query("Resources | project name")).total == 1
    else:
        with pytest.raises(ServiceResponseError):
            await service.query("Resources | project name")


@pytest.mark.asyncio
async def test_a_refused_query_says_what_is_wrong_and_where(graph) -> None:
    service, _ = graph(1)
    kql = "Resources | project name, tier ==tostring(sku)"

    def refuse(details: list[dict]):
        def resources(request):
            error = HttpResponseError("(BadRequest) Please provide below info")
            error.response = SimpleNamespace(json=lambda: {"error": {"details": details}})
            raise error

        return resources

    general = {"code": "InvalidQuery", "message": "Query is invalid."}
    syntax = {"code": "ParserFailure", "message": "ParserFailure", "line": 1, "token": "=="}
    service._client.resources = refuse([general, {**syntax, "characterPositionInLine": 31}])
    with pytest.raises(QueryRejected, match="Syntax error at '==' after: Resources .* tier $"):
        await service.query(kql)

    unknown = {"code": "Default", "message": "Failed to resolve scalar expression named 'os'"}
    service._client.resources = refuse([general, unknown])
    with pytest.raises(QueryRejected, match="^Failed to resolve scalar expression named 'os'$"):
        await service.query(kql)

    service._client.resources = refuse([])
    with pytest.raises(HttpResponseError):
        await service.query(kql)
