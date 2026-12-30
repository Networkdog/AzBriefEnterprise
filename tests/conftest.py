"""Shared fixtures, factories, and fakes."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Optional
from zlib import crc32

import pytest

from src.agent.foundry import AgentReply
from src.agent.models import (
    ActionItem,
    AffectedResource,
    ImpactGroup,
    SubscriptionShare,
    UpdateReport,
)
from src.config import get_settings
from src.rss.parser import AzureUpdate

LEARN = "https://learn.microsoft.com/en-us/azure"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep a developer's Foundry settings out of the tests and settings out of each other."""
    for name in (
        "FOUNDRY_PROJECT_ENDPOINT",
        "FOUNDRY_MODEL_DEPLOYMENT",
        "ORGANIZATION_PROFILE",
        "AZBRIEF_SUBSCRIPTION_IDS",
    ):
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make_update(update_id: str = "123456", **changes: Any) -> AzureUpdate:
    """An announcement with one documentation link."""
    values: dict[str, Any] = dict(
        id=update_id,
        title="Retirement: TLS 1.0 for Contoso Storage ends on 1 February 2027",
        description="TLS 1.0 support ends.",
        link=f"https://azure.microsoft.com/updates?id={update_id}",
        published_date=datetime(2026, 12, 7, 9, tzinfo=timezone.utc),
        categories=["Storage", "Retirements"],
        azure_services=["Azure Storage"],
        update_type="Retirement",
        status=None,
        learn_more_links=[{"text": "TLS guidance", "url": f"{LEARN}/storage/tls"}],
        detail_description="TLS 1.0 support ends on February 1, 2027. Move to TLS 1.2.",
    )
    return AzureUpdate(**{**values, **changes})


def make_resource(name: str, subscription: str = "prod-order", **settings: str) -> AffectedResource:
    """A storage account in a subscription whose id is derived from its name."""
    subscription_id = f"00000000-0000-4000-8000-{crc32(subscription.encode()):012d}"
    return AffectedResource(
        id=f"/subscriptions/{subscription_id}/resourceGroups/rg-{subscription}/providers/"
        f"Microsoft.Storage/storageAccounts/{name}",
        name=name,
        type="microsoft.storage/storageaccounts",
        resource_group=f"rg-{subscription}",
        subscription_id=subscription_id,
        subscription_name=subscription,
        location="koreacentral",
        settings=settings or {"minimumTls": "TLS1_0"},
    )


def make_group(
    resources: list[AffectedResource], group_id: str = "G1", **changes: Any
) -> ImpactGroup:
    """An impact group that is counted from its resources unless told otherwise."""
    shares: dict[str, SubscriptionShare] = {}
    for item in resources:
        share = shares.setdefault(
            item.subscription_id,
            SubscriptionShare(id=item.subscription_id, name=item.subscription_name, resources=0),
        )
        share.resources += 1
    values: dict[str, Any] = dict(
        id=group_id,
        label="TLS 1.0 허용: 2027년 2월 1일부터 연결 거부",
        resource_count=len(resources),
        subscription_count=len(shares),
        subscriptions=list(shares.values()),
        resources=resources,
        kql="Resources | where type =~ 'microsoft.storage/storageaccounts'",
    )
    return ImpactGroup(**{**values, **changes})


def make_report(update_id: str = "123456", **changes: Any) -> UpdateReport:
    """A finished report that asks for one action on one resource."""
    values: dict[str, Any] = dict(
        update_id=update_id,
        update_title="Retirement: TLS 1.0 for Contoso Storage ends on 1 February 2027",
        headline="Storage의 TLS 1.0 연결 중단",
        summary="2027년 2월 1일부터 TLS 1.0으로 연결하는 클라이언트는 접속하지 못합니다.",
        category="retirement",
        importance="high",
        impact_level="high",
        relevance="relevant",
        effective_date="2027-02-01",
        body="### 연결 거부\n\nTLS 1.0 클라이언트는 연결하지 못합니다.",
        environment="`prod-order / stlegacy`가 TLS 1.0을 허용합니다.",
        impact_groups=[make_group([make_resource("stlegacy")])],
        actions=[
            ActionItem(
                task="최소 TLS 버전을 1.2로 상향",
                deadline="2027-02-01",
                targets=["G1"],
                steps=["클라이언트 버전을 확인합니다."],
            )
        ],
    )
    return UpdateReport(**{**values, **changes})


class FakeAgents:
    """Stands in for the Foundry agents: answers by role, in order, and records prompts."""

    def __init__(self, **answers: list[str]):
        self.answers = {role: list(texts) for role, texts in answers.items()}
        self.prompts: list[tuple[str, str]] = []
        self.tool_outputs: list[str] = []
        self.tool_calls: list[tuple[str, str]] = []
        self.corrections: list[str] = []

    async def invoke(
        self,
        role: str,
        prompt: str,
        *,
        call_tool: Any = None,
        review: Any = None,
        corrections: int = 1,
        **_: Any,
    ) -> AgentReply:
        self.prompts.append((role, prompt))
        if role == "reviewer":  # the service refuses a json_object request without the word
            assert "json" in prompt.lower()
        if call_tool is not None:
            for name, arguments in self.tool_calls:
                self.tool_outputs.append(await call_tool(name, arguments))
        text = self.answers[role].pop(0)
        while review is not None and corrections > 0:
            self.corrections.append(await review(text))
            if not self.corrections[-1]:
                break
            corrections -= 1
            text = self.answers[role].pop(0)
        return AgentReply(text, 1, 100, 0, 10, 0.1)

    async def close(self) -> None:
        return None


class FakeLearn:
    """Documentation service over an in-memory set of pages."""

    def __init__(self, pages: dict[str, dict[str, Any]], hits: Optional[list[dict]] = None):
        self.pages = pages
        self.hits = hits or []
        self.fetched: list[str] = []
        self.searched: list[str] = []

    async def fetch_documentation_page(self, url: str) -> dict[str, Any]:
        self.fetched.append(url)
        page = self.pages.get(url)
        if page is None:
            return {"success": False, "data": None, "error": "HTTP 404"}
        data = {"url": url, "title": url.rsplit("/", 1)[-1], "links": [], "visuals": [], **page}
        return {"success": True, "data": data, "error": ""}

    async def search(self, query: str, top: int = 5) -> list[dict[str, str]]:
        self.searched.append(query)
        return self.hits[:top]

    async def close(self) -> None:
        return None


@pytest.fixture
def fakes() -> SimpleNamespace:
    """Fakes for tests that build them with their own data."""
    return SimpleNamespace(Agents=FakeAgents, Learn=FakeLearn)


@pytest.fixture
def factory() -> SimpleNamespace:
    """Factories of domain objects."""
    return SimpleNamespace(
        update=make_update, resource=make_resource, group=make_group, report=make_report
    )


@pytest.fixture
def sample_update() -> AzureUpdate:
    """One announcement."""
    return make_update()


@pytest.fixture
def sample_rss_xml() -> str:
    """Release feed with three announcements."""
    return """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0">
  <channel>
    <title>Azure updates</title>
    <link>https://azure.microsoft.com/en-us/updates/</link>
    <item>
      <title>Generally Available: Azure Blob Storage SFTP Resumable Uploads</title>
      <link>https://azure.microsoft.com/updates?id=123456</link>
      <guid>https://azure.microsoft.com/updates?id=123456</guid>
      <description>&lt;p&gt;SFTP now supports resumable uploads for Blob Storage.&lt;/p&gt;</description>
      <pubDate>Mon, 10 Mar 2026 18:00:00 Z</pubDate>
      <category>Blob Storage</category>
      <category>Storage</category>
      <category>Features</category>
    </item>
    <item>
      <title>Public Preview: AKS Automatic Node Repair</title>
      <link>https://azure.microsoft.com/updates?id=123457</link>
      <guid>https://azure.microsoft.com/updates?id=123457</guid>
      <description>AKS node repair is now in preview.</description>
      <pubDate>Tue, 11 Mar 2026 12:00:00 Z</pubDate>
      <category>AKS</category>
      <category>Containers</category>
    </item>
    <item>
      <title>Retirement: Classic VMs will be retired on September 6, 2023</title>
      <link>https://azure.microsoft.com/updates?id=100001</link>
      <guid>https://azure.microsoft.com/updates?id=100001</guid>
      <description>Classic VMs are being retired.</description>
      <pubDate>Wed, 12 Mar 2026 09:00:00 Z</pubDate>
      <category>Virtual Machines</category>
      <category>Retirements</category>
    </item>
  </channel>
</rss>"""
