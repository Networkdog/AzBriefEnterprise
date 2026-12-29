"""The digest lists every update and carries the articles a reader has to see."""

import re
from datetime import date

import pytest

from src.agent.models import RoleFit
from src.config import get_settings
from src.email.digest import MAX_ARTICLES, DigestItem, build_digest
from src.email.service import EmailService
from src.email.transport import MailTransportError

TODAY = date(2026, 12, 24)


def _item(factory, number: int, *, archive: bool = True, **changes) -> DigestItem:
    update_id = str(number)
    return DigestItem(
        factory.update(update_id),
        factory.report(update_id, headline=f"소식 {number}", **changes),
        archive_url=f"https://app.example/archive/{number}" if archive else "",
    )


def _quiet(factory, number: int, **options) -> DigestItem:
    return _item(
        factory,
        number,
        category="new_feature",
        relevance="not_relevant",
        importance="low",
        impact_level="low",
        impact_groups=[],
        actions=[],
        effective_date="",
        **options,
    )


def test_every_update_is_listed_and_only_important_ones_are_printed_in_full(factory) -> None:
    items = [
        *(_quiet(factory, number) for number in range(1, 6)),
        _item(factory, 6),
        _item(factory, 7, actions=[], relevance="opportunity", category="new_feature"),
        DigestItem(factory.update("8", title="Launched: <unexplained>")),
    ]
    message = build_digest(items, date_range="2026-12-07 ~ 2026-12-13", today=TODAY)

    assert message.subject == (
        "[AzBrief] 조치 필요 1건 · 우리 환경 관련 1건 · 그 밖의 소식 6건 | 2026-12-07 ~ 2026-12-13"
    )
    articles = re.findall(r'<a name="(article-\d+)"', message.html)
    assert articles == ["article-1", "article-2"]
    assert (
        message.html.index("소식 6") < message.html.index("소식 7") < message.html.index("소식 1<")
    )
    assert 'href="https://app.example/archive/3"' in message.html
    assert "Launched: &lt;unexplained&gt;" in message.html
    assert "이번에는 해설서를 만들지 못했습니다" in message.html
    assert "D-39" in message.html  # 2027-02-01까지
    for number in range(1, 9):
        assert (f"소식 {number}" if number < 8 else "Launched: <unexplained>") in message.text


def test_a_short_digest_prints_everything(factory) -> None:
    message = build_digest([_quiet(factory, 1), _quiet(factory, 2)], today=TODAY)
    assert message.html.count('<a name="article-') == 2


def test_the_article_limit_never_drops_a_call_to_action(factory) -> None:
    items = [_item(factory, number) for number in range(1, MAX_ARTICLES + 4)]
    items += [_quiet(factory, 100 + number, archive=False) for number in range(5)]
    message = build_digest(items, today=TODAY)

    assert message.html.count('<a name="article-') == MAX_ARTICLES + 3
    # 아카이브 링크를 줄 수 없는 독자에게는 공지 원문을 연결한다.
    assert 'href="https://azure.microsoft.com/updates?id=101"' in message.html


def test_a_retirement_that_owners_have_to_check_is_counted_down_too(factory) -> None:
    unclear = _item(factory, 1, relevance="unknown", effective_date="2027-04-20")
    unrelated = _item(factory, 2, relevance="not_relevant", effective_date="2027-05-20", actions=[])
    html = build_digest([unclear, unrelated], today=TODAY).html
    assert "D-117" in html and "D-147" not in html


def test_role_fit_orders_the_list_and_is_shown_with_its_reason(factory) -> None:
    first, second = _item(factory, 1), _item(factory, 2)
    rated = DigestItem(
        second.update,
        second.report,
        second.archive_url,
        RoleFit(level="high", note="직접 담당합니다."),
    )
    message = build_digest([first, rated], today=TODAY)
    assert message.html.index("소식 2") < message.html.index("소식 1")
    assert "직무연관성" in message.html and "직접 담당합니다." in message.html
    assert "직무연관성" not in build_digest([first], today=TODAY).html


def test_the_layout_survives_clients_without_style_support(factory) -> None:
    html = build_digest([_item(factory, 1)], today=TODAY).html
    assert '<!--[if mso]><table role="presentation"' in html
    assert "max-width:640px" in html and 'lang="ko"' in html
    body = re.sub(r"(?s)<!--.*?-->", "", html.split("</head>", 1)[1])
    unstyled = [
        tag for tag in re.findall(r"<(?:p|h1|h2|h3|td)\b[^>]*>", body) if "style=" not in tag
    ]
    assert unstyled == []


class _Transport:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.payloads = []

    async def send(self, payload):
        self.payloads.append(payload)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def mail(monkeypatch):
    """Email service whose transport answers with the given outcomes."""
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv("MAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_SENDER_ADDRESS", "azbrief@example.com")
    monkeypatch.setattr("src.email.service.RETRY_DELAY_S", 0)
    get_settings.cache_clear()

    def build(*outcomes) -> tuple[EmailService, _Transport]:
        service = EmailService()
        service._transport = transport = _Transport(*outcomes)
        return service, transport

    return build


@pytest.mark.asyncio
async def test_only_a_refused_message_is_sent_again(mail, factory) -> None:
    items = [_item(factory, 1)]
    service, transport = mail(MailTransportError("busy", 429), {"id": "m1"})
    assert await service.send_digest(items, recipient="a@example.com")
    assert len(transport.payloads) == 2
    assert transport.payloads[0]["recipients"] == {"to": [{"address": "a@example.com"}]}
    assert service.last_delivery_error is None

    # 접수 여부를 알 수 없는 오류에서 다시 보내면 같은 메일이 두 번 갈 수 있다.
    service, transport = mail(MailTransportError("timeout"), {"id": "m2"})
    assert not await service.send_digest(items, recipient="a@example.com")
    assert len(transport.payloads) == 1
    assert service.last_delivery_error["error_type"] == "MailTransportError"


@pytest.mark.asyncio
async def test_without_mail_settings_the_digest_is_printed(monkeypatch, capsys, factory) -> None:
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv("MAIL_ENABLED", "false")
    get_settings.cache_clear()
    assert await EmailService().send_digest([_item(factory, 1)])
    assert "소식 1" in capsys.readouterr().out
    assert not await EmailService().send_digest([])
