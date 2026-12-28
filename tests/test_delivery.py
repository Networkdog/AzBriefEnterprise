"""Recipients get their language and scope, and nothing from outside of their scope."""

from __future__ import annotations

from typing import Optional

import pytest

import src.delivery as delivery
from scripts.offline_graph import OfflineResourceGraph
from src.agent.audience import narrow_report
from src.agent.models import ActionItem, Figure, RoleFit
from src.agent.scope import AnalysisScope
from src.config import Subscriber
from src.email.digest import DigestItem

ORDER = "11111111-1111-4111-8111-111111111111"
SHOP = "22222222-2222-4222-8222-222222222222"
KQL = (
    "Resources | where type =~ 'microsoft.storage/storageaccounts' "
    "| project id, name, type, resourceGroup, subscriptionId, location"
)


def _graph() -> OfflineResourceGraph:
    def account(name: str, subscription: str) -> dict:
        return {
            "id": f"/subscriptions/{subscription}/resourceGroups/rg-data/providers/"
            f"Microsoft.Storage/storageAccounts/{name}",
            "name": name,
            "type": "microsoft.storage/storageaccounts",
            "resourceGroup": "rg-data",
            "subscriptionId": subscription,
            "location": "koreacentral",
        }

    containers = [
        {
            "name": name,
            "type": "microsoft.resources/subscriptions",
            "subscriptionId": key,
            "id": f"/subscriptions/{key}",
        }
        for key, name in ((ORDER, "prod-order"), (SHOP, "prod-shop"))
    ]
    accounts = [account("storder1", ORDER), account("stshop1", SHOP), account("stshop2", SHOP)]
    return OfflineResourceGraph({"Resources": accounts, "ResourceContainers": containers})


@pytest.fixture
async def report(factory):
    """Report over both subscriptions that mentions each of them by name."""
    from src.agent.research import build_group

    graph = _graph()
    group = await build_group(graph, "G1", "TLS 1.0 허용", await graph.query(KQL))
    return factory.report(
        body="### 제목\n\n모두에게 같은 설명입니다.\n\n`prod-shop / stshop1`은 예외입니다.\n\n[[F1]]",
        environment="`prod-order / storder1`과 `prod-shop / stshop1`이 해당합니다.",
        figures=[
            Figure(
                id="F1", kind="comparison", title="비교", columns=["a", "b"], rows=[["stshop2", ""]]
            )
        ],
        impact_groups=[group],
        actions=[
            ActionItem(
                task="최소 TLS 버전을 올립니다.",
                targets=["G1"],
                steps=["클라이언트를 확인합니다.", "stshop1부터 바꿉니다."],
                command="az storage account update -n stshop1",
            )
        ],
        open_questions=["prod-shop의 앱 버전은 확인하지 못했습니다."],
    )


@pytest.mark.asyncio
async def test_a_scoped_reader_sees_recounted_groups_and_no_foreign_names(report) -> None:
    narrowed = await narrow_report(report, AnalysisScope(subscriptions=(ORDER,)), _graph())

    assert [group.resource_count for group in narrowed.impact_groups] == [1]
    assert narrowed.environment.startswith("담당 범위에서 확인된 해당 리소스는 1개")
    assert "모두에게 같은 설명입니다." in narrowed.body
    assert narrowed.actions[0].steps == ["클라이언트를 확인합니다."]
    assert narrowed.actions[0].command == ""
    content = narrowed.model_dump_json()
    assert not any(name in content for name in ("prod-shop", "stshop1", "stshop2", SHOP, "[[F1]]"))
    # 원본은 그대로 남는다.
    assert report.impact_groups[0].resource_count == 3


@pytest.mark.asyncio
async def test_a_reader_without_concerned_resources_is_told_so(report) -> None:
    scope = AnalysisScope(resource_groups=("rg-unrelated",))
    narrowed = await narrow_report(report, scope, _graph())

    assert narrowed.impact_groups == [] and narrowed.actions == []
    assert narrowed.relevance.value == "not_relevant"
    assert narrowed.impact_level == "low"
    assert "해당하는 리소스를 찾지 못했습니다" in narrowed.environment


class _Analyzer:
    """Adapts reports in memory and records how often each version was built."""

    def __init__(self, fail_narrow: bool = False, fail_translate: bool = False):
        self.calls: list[str] = []
        self.fail_narrow = fail_narrow
        self.fail_translate = fail_translate

    async def translate(self, report, language):
        self.calls.append(f"translate:{language}")
        if self.fail_translate:
            raise RuntimeError("translation exploded")
        return report.model_copy(update={"language": language, "headline": f"[{language}]"})

    async def narrow(self, report, scope):
        self.calls.append(f"narrow:{report.language}")
        if self.fail_narrow:
            raise RuntimeError("query rejected")
        return report.model_copy(update={"environment": "scoped"})

    async def rate_for_role(self, reports, subscriber):
        return {report.update_id: RoleFit(level="high") for report in reports if subscriber.role}


class _Mail:
    def __init__(self, reject: str = ""):
        self.sent: dict[str, list[DigestItem]] = {}
        self.reject = reject
        self.last_delivery_error: Optional[dict] = None

    async def send_digest(self, items, *, date_range="", recipient="", language=""):
        if recipient and recipient == self.reject:
            self.last_delivery_error = {
                "error_type": "MailTransportError",
                "message": "Graph sendMail returned HTTP 403",
                "status_code": 403,
            }
            return False
        self.sent[recipient] = list(items)
        return True


@pytest.fixture
def deliver(monkeypatch, factory):
    """Send two updates to the given subscribers and collect the reported issues."""
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    items = [
        DigestItem(factory.update("1"), factory.report("1"), "https://app/archive/1"),
        DigestItem(
            factory.update("2"),
            factory.report(
                "2",
                actions=[],
                relevance="not_relevant",
                importance="low",
                impact_level="low",
                impact_groups=[],
            ),
            "https://app/archive/2",
        ),
    ]

    async def _deliver(subscribers, analyzer=None, mail=None, **options):
        class Configuration:
            async def get_subscribers(self):
                return subscribers

        monkeypatch.setattr(delivery, "get_admin_configuration", Configuration)
        issues: list[tuple[str, str]] = []
        mail = mail or _Mail()
        sent = await delivery.deliver_digest(
            items,
            analyzer=analyzer or _Analyzer(),
            email_service=mail,
            issue=lambda stage, message, **_: issues.append((stage, message)),
            **options,
        )
        return sent, mail, issues

    return _deliver


def _person(email: str, **changes) -> Subscriber:
    return Subscriber(email=email, name=email.split("@")[0], **changes)


@pytest.mark.asyncio
async def test_each_language_and_scope_is_prepared_once_for_all_recipients(deliver) -> None:
    analyzer = _Analyzer()
    sent, mail, issues = await deliver(
        [
            _person("ko@example.com", role="Security"),
            _person("en1@example.com", language="en"),
            _person("en2@example.com", language="en"),
            _person("team1@example.com", subscriptions=[ORDER]),
            _person("team2@example.com", subscriptions=[ORDER]),
        ],
        analyzer,
    )

    assert sent and issues == []
    assert sorted(analyzer.calls) == ["narrow:ko"] * 2 + ["translate:en"] * 2
    assert mail.sent["en1@example.com"][0].report.headline == "[en]"
    assert mail.sent["ko@example.com"][0].role_fit.level == "high"
    assert mail.sent["ko@example.com"][0].archive_url == "https://app/archive/1"
    # 범위가 제한된 구독자에게는 전체 환경이 담긴 공용 글의 링크를 주지 않는다.
    assert {item.archive_url for item in mail.sent["team1@example.com"]} == {""}


@pytest.mark.asyncio
async def test_a_failed_restriction_withholds_the_report(deliver) -> None:
    sent, mail, issues = await deliver(
        [_person("team@example.com", subscriptions=[ORDER])], _Analyzer(fail_narrow=True)
    )
    assert sent
    assert [item.report for item in mail.sent["team@example.com"]] == [None, None]
    assert {stage for stage, _ in issues} == {"digest"}


@pytest.mark.asyncio
async def test_a_failed_translation_falls_back_to_the_original(deliver) -> None:
    _, mail, issues = await deliver(
        [_person("en@example.com", language="en")], _Analyzer(fail_translate=True)
    )
    assert mail.sent["en@example.com"][0].report.language == "ko"
    assert "Translation to 'en' failed" in issues[0][1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("level", "expected"),
    [("all", ["1", "2"]), ("important_and_above", ["1"]), ("critical_only", ["1"])],
)
async def test_the_notification_level_is_respected(deliver, level, expected) -> None:
    _, mail, _ = await deliver([_person("a@example.com", alert_level=level)])
    assert [item.update.id for item in mail.sent["a@example.com"]] == expected


@pytest.mark.asyncio
async def test_a_rejected_recipient_is_reported_without_the_address(deliver) -> None:
    people = [_person("a@example.com"), _person("b@example.com")]
    sent, mail, issues = await deliver(people, mail=_Mail(reject="b@example.com"))

    assert not sent
    assert list(mail.sent) == ["a@example.com"]
    assert issues == [
        (
            "delivery",
            "Digest for recipient #2 was not delivered: Graph sendMail returned HTTP 403",
        )
    ]


@pytest.mark.asyncio
async def test_one_address_can_be_served_with_or_without_a_profile(deliver) -> None:
    people = [_person("a@example.com", language="en"), _person("b@example.com")]
    _, mail, _ = await deliver(people, recipient="A@example.com")
    assert list(mail.sent) == ["a@example.com"]
    _, mail, _ = await deliver(people, recipient="guest@example.com")
    assert list(mail.sent) == ["guest@example.com"]
