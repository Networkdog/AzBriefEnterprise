"""ARM reads and the subscription list every query and report relies on."""

import asyncio

import httpx
import pytest

import src.services.arm as module
from src.config import get_settings
from src.services.arm import ArmClient, ArmError
from src.services.shared_result import SharedResult

ORDER = "11111111-1111-4111-8111-111111111111"
SHOP = "22222222-2222-4222-8222-222222222222"
OLD = "33333333-3333-4333-8333-333333333333"


@pytest.fixture
def arm(monkeypatch):
    """Client whose HTTP requests are answered by a function."""
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    get_settings.cache_clear()

    def build(respond):
        real = httpx.AsyncClient
        transport = httpx.MockTransport(respond)
        monkeypatch.setattr(module.httpx, "AsyncClient", lambda **_: real(transport=transport))
        client = ArmClient()

        async def headers():
            return {}

        client._headers = headers
        return client

    return build


def _subscriptions(request: httpx.Request) -> httpx.Response:
    items = [
        {"subscriptionId": ORDER, "displayName": "prod-order", "state": "Enabled"},
        {"subscriptionId": SHOP, "displayName": "prod-shop", "state": "Enabled"},
        {"subscriptionId": OLD, "displayName": "old", "state": "Disabled"},
    ]
    if "page=2" in str(request.url):
        return httpx.Response(200, json={"value": items[1:]})
    link = "https://management.azure.com/subscriptions?page=2"
    return httpx.Response(200, json={"value": items[:1], "nextLink": link})


@pytest.mark.asyncio
async def test_enabled_subscriptions_are_read_once_across_pages(arm, monkeypatch) -> None:
    requests = []

    def respond(request):
        requests.append(str(request.url))
        return _subscriptions(request)

    client = arm(respond)
    results = await asyncio.gather(*(client.subscriptions() for _ in range(3)))
    assert [item["name"] for item in results[0]] == ["prod-order", "prod-shop"]
    assert len(requests) == 2

    monkeypatch.setenv("AZBRIEF_SUBSCRIPTION_IDS", SHOP.upper())
    get_settings.cache_clear()
    assert [item["name"] for item in await arm(_subscriptions).subscriptions()] == ["prod-shop"]


@pytest.mark.asyncio
async def test_a_paging_link_to_another_host_is_not_followed(arm) -> None:
    def respond(request):
        assert request.url.host == "management.azure.com"
        return httpx.Response(200, json={"value": [1], "nextLink": "https://evil.example/next"})

    assert await arm(respond).get("/subscriptions", "2022-12-01") == [1]


@pytest.mark.asyncio
async def test_an_arm_error_names_status_code_and_reason(arm) -> None:
    body = {"error": {"code": "AuthorizationFailed", "message": "No read access"}}
    client = arm(lambda _: httpx.Response(403, json=body))
    with pytest.raises(ArmError, match="HTTP 403 .*AuthorizationFailed: No read access") as caught:
        await client.get("/subscriptions", "2022-12-01")
    assert caught.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example/subscriptions/1",
        "/subscriptions/1/../../secrets",
        "/subscriptions/1?api-version=x",
        "/tenants",
    ],
)
async def test_reads_stay_on_resource_paths(path: str) -> None:
    with pytest.raises(ArmError, match="must start with"):
        await ArmClient().get(path, "2024-01-01")


@pytest.mark.asyncio
async def test_a_failed_shared_load_is_retried_by_the_next_caller() -> None:
    outcomes = [RuntimeError("down"), "value"]

    async def load():
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    shared = SharedResult(load, ttl_s=60)
    with pytest.raises(RuntimeError):
        await shared.get()
    assert await shared.get() == "value"
    assert await shared.get() == "value"
