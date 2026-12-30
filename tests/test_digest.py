"""The digest lists every update and carries the articles a reader has to see."""

import asyncio
import html as html_module
import re
from dataclasses import replace
from datetime import date

import pytest

from src.agent.models import Figure, RoleFit, SubscriptionShare
from src.config import get_settings
from src.email import pictures
from src.email.digest import DigestItem, build_digest
from src.email.service import EmailService
from src.email.transport import MailTransportError
from src.report_html import COLORS

TODAY = date(2026, 12, 24)


def _item(factory, number: int, *, archive: bool = True, **changes) -> DigestItem:
    update_id = str(number)
    return DigestItem(
        factory.update(update_id),
        factory.report(update_id, headline=f"소식 {number}", **changes),
        archive_url=f"https://app.example/archive/{number}" if archive else "",
    )


_EXTRAS = re.compile(r"(?s)<!--\[if !mso\]><!-->(.*?)<!--<!\[endif\]-->")


def _words(markup: str) -> str:
    """Text that every mail app shows of a part of the mail, which may begin inside of a tag."""
    markup = re.sub(r"^[^<>]*>", "", _EXTRAS.sub("", markup))
    text = html_module.unescape(re.sub(r"<[^>]+>", " ", markup))
    return re.sub(r"\s+", " ", text).strip()


def _printed(markup: str) -> list[str]:
    """Titles of the reports in the mail."""
    return re.findall(r'<h1 class="azb-title"[^>]*>(.*?)</h1>', markup)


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


def test_every_update_is_listed_and_every_explained_one_is_printed(factory) -> None:
    items = [
        *(_quiet(factory, number) for number in range(1, 6)),
        _item(factory, 6),
        _item(factory, 7, actions=[], relevance="opportunity", category="new_feature"),
        DigestItem(factory.update("8", title="Launched: <unexplained>")),
    ]
    message = build_digest(items, date_range="2026-12-07 ~ 2026-12-13", today=TODAY)

    assert message.subject == (
        "[AzBrief] 조치 필요 1건 · 우리 환경 관련 1건 · 그 밖의 소식 6건 | 12월 7일 – 13일"
    )
    status = _words(message.html.split('name="top"', 1)[1])
    assert status.startswith(
        "2026년 50주차 AzBrief Azure 업데이트 해설 "
        "12월 7일 – 13일 · 업데이트 8건 · 조치 필요 1건 · 첫 기한 2027년 2월 1일"
    )
    assert _printed(message.html) == [f"소식 {number}" for number in (6, 7, 1, 2, 3, 4, 5)]
    assert 'href="https://app.example/archive/3"' in message.html
    assert "Launched: &lt;unexplained&gt;" in message.html
    assert "이번에는 해설서를 만들지 못했습니다" in message.html
    assert "D-39" in message.html  # 2027-02-01까지
    for number in range(1, 9):
        assert (f"소식 {number}" if number < 8 else "Launched: <unexplained>") in message.text


def test_a_headline_leads_to_its_report_and_the_end_of_the_report_back(factory) -> None:
    items = [_quiet(factory, 2), _item(factory, 1), DigestItem(factory.update("3"))]
    message = build_digest(items, today=TODAY)
    page, *reports = re.split(r'(?=<a name="article-\d+")', message.html)

    assert len(reports) == 2
    for number, report in enumerate(reports, start=1):
        story = page.split(f'<a name="story-{number}"', 1)[1].split("</h2>", 1)[0]
        assert f'<a href="#article-{number}"' in story and f"소식 {number}</a>" in story
        assert report.startswith(f'<a name="article-{number}"')
        assert _words(report).startswith(f"해설 {number} / 2 ")
        assert f"해설 {number} 끝 · 소식 {number} 목록으로 ↑" in _words(report)
        assert f'<a href="#story-{number}"' in report
    # The color of the band and of the closing line tells which report asks for action.
    urgent, quiet = reports
    accent = COLORS["accent"]
    assert "조치 필요 · 지원 종료" in _words(urgent) and f'bgcolor="{accent}"' in urgent
    assert f"4px solid {accent}" in urgent and accent not in quiet.split("<h1", 1)[0]
    assert f"4px solid {COLORS['ink']}" in quiet


def test_behind_the_limit_stays_what_asks_for_action(factory, monkeypatch) -> None:
    monkeypatch.setattr("src.email.digest.MAX_ARTICLES", 2)
    items = [_item(factory, number) for number in (1, 2, 3)]
    items += [_quiet(factory, 4), _quiet(factory, 5, archive=False)]
    message = build_digest(items, today=TODAY)

    assert _printed(message.html) == ["소식 1", "소식 2", "소식 3"]
    # The others lead to the Archive, or to the announcement for readers without access to it.
    for target, words in (
        ("https://app.example/archive/4", "아카이브에서 보기 →"),
        ("https://azure.microsoft.com/updates?id=5", "Azure 공지 원문 →"),
    ):
        assert re.search(f'<a href="{re.escape(target)}"[^>]*>소식', message.html)
        assert words in _words(message.html) and target in message.text


def test_a_retirement_that_owners_have_to_check_is_counted_down_too(factory) -> None:
    unclear = _item(factory, 1, relevance="unknown", effective_date="2027-04-20", actions=[])
    unrelated = _item(factory, 2, relevance="not_relevant", effective_date="2027-05-20", actions=[])
    html = build_digest([unclear, unrelated], today=TODAY).html
    assert "D-117" in html and "D-147" not in html


def test_the_front_page_gives_every_update_the_room_it_deserves(factory) -> None:
    urgent = [_item(factory, 1), _item(factory, 2, importance="medium")]
    news = [_quiet(factory, number) for number in range(3, 10)]
    page = build_digest([*news, *urgent], today=TODAY).html.split('name="article-1"', 1)[0]

    lead, second, *columns = re.findall(r"<h2.*?</h2>", page)
    assert "azb-lead" in lead and "소식 1" in lead
    assert "font-size:21.5px" in second and "소식 2" in second
    assert len(columns) == 7 and all("font-size:16px" in title for title in columns)
    # Seven stories fill rows of three, two, and two: none stands alone in its row.
    rows = page.split('<td class="azb-pad"')
    assert [row.count("<h2") for row in rows if "<h2" in row] == [1, 1, 3, 2, 2]
    assert _words(page).count("해설 읽기 ↓") == 9


def test_a_summary_is_told_once(factory) -> None:
    told = "오래된 연결은 2월부터 끊깁니다."
    html = build_digest([_item(factory, 1, summary=told)], today=TODAY).html
    assert html.count(told) == 1
    folded = _rated(_item(factory, 1, summary=told, archive=False), "low")
    assert told in build_digest([folded], today=TODAY).html.split('name="article-1"', 1)[1]


@pytest.mark.parametrize(
    ("date_range", "shown"),
    [
        (
            "2026-11-30 ~ 2026-12-06",
            "2026년 49주차 AzBrief Azure 업데이트 해설 11월 30일 – 12월 6일 ·",
        ),
        (
            "2026-12-28 ~ 2027-01-03",
            "2026년 53주차 AzBrief Azure 업데이트 해설 12월 28일 – 1월 3일 ·",
        ),
        (
            "2026-12-01 ~ 2026-12-20",
            "2026년 12월 24일 AzBrief Azure 업데이트 해설 2026년 12월 1일 – 2026년 12월 20일 ·",
        ),
        ("2026-12-24", "2026년 12월 24일 AzBrief Azure 업데이트 해설 업데이트 1건"),
        ("", "2026년 12월 24일 AzBrief Azure 업데이트 해설 업데이트 1건"),
    ],
)
def test_the_period_is_written_in_words(factory, date_range, shown) -> None:
    html = build_digest([_quiet(factory, 1)], date_range=date_range, today=TODAY).html
    assert _words(html.split('name="top"', 1)[1]).startswith(shown)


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


def _rated(item: DigestItem, level: str) -> DigestItem:
    return replace(item, role_fit=RoleFit(level=level))


def test_what_lies_outside_the_work_of_a_reader_is_folded_but_never_missing(factory) -> None:
    others = _rated(_item(factory, 1, summary="오래된 연결은 2월부터 끊깁니다."), "low")
    own = [_rated(_quiet(factory, number), "medium") for number in range(2, 6)]
    message = build_digest([others, *own], today=TODAY)

    assert message.subject == "[AzBrief] 그 밖의 소식 4건 · 접어 둔 소식 1건"
    # The front page has only the title and a hint that others have to act, behind the own work.
    page, last = message.html.split('<a name="article-5"', 1)
    line = page.split("담당 업무와 거리가 먼 업데이트", 1)[1].split("</table>", 1)[0]
    assert _words(line).endswith("소식 1 조치 필요 해설 읽기 ↓") and 'href="#article-5"' in line
    assert "끊깁니다" not in _words(page) and "끊깁니다" in "".join(_EXTRAS.findall(line))
    # Its report comes last and brings the summary that the front page left out.
    assert _printed(message.html)[-1] == "소식 1" and "끊깁니다" in last
    assert _words(last).startswith("해설 5 / 5 담당 업무 외 · 조치 필요 · 지원 종료")
    assert "소식 1 (조치 필요)" in message.text and "archive/1" in message.text


def test_behind_the_limit_stays_what_can_only_be_read_in_the_mail(factory, monkeypatch) -> None:
    monkeypatch.setattr("src.email.digest.MAX_ARTICLES", 1)
    own = _rated(_quiet(factory, 1), "medium")
    stored = _rated(_quiet(factory, 2), "low")
    unstored = _rated(_quiet(factory, 3, archive=False), "low")
    html = build_digest([own, stored, unstored], today=TODAY).html
    assert _printed(html) == ["소식 1", "소식 3"]
    assert re.search('<a href="https://app.example/archive/2"[^>]*>소식 2', html)


def test_a_reader_learns_that_nothing_belongs_to_the_own_work(factory) -> None:
    folded = _rated(_quiet(factory, 1), "low")
    unexplained = DigestItem(factory.update("2"))
    assert "바로 이어지는 업데이트가 없습니다" in build_digest([folded, unexplained]).html
    unrated = build_digest([_quiet(factory, 1), unexplained]).html
    assert "바로 이어지는 업데이트가 없습니다" not in unrated and "거리가 먼" not in unrated


def _illustrated(factory, number: int, **options) -> DigestItem:
    scene = {
        "kind": "fit",
        "platform": "Storage",
        "parts": [
            {"name": "TLS 1.0", "object": "lock", "state": "limited"},
            {"name": "TLS 1.2", "object": "lock", "state": "new"},
        ],
    }
    figure = Figure(id="F1", kind="scene", title="TLS 1.2만 받습니다", scene=scene)
    return _item(factory, number, body="### 제목\n\n본문\n\n[[F1]]", figures=[figure], **options)


def test_the_scenes_of_printed_articles_travel_with_the_mail(factory, monkeypatch) -> None:
    monkeypatch.setattr("src.email.digest.MAX_ARTICLES", 1)
    elsewhere = _rated(_illustrated(factory, 2), "low")
    message = build_digest([_illustrated(factory, 1), elsewhere], today=TODAY)

    [image] = message.images  # a report that is read in the Archive needs no picture in the mail
    assert image.content.startswith(b"\x89PNG")
    assert f'src="cid:{image.content_id}"' in message.html
    assert "cid:" not in message.standalone_html()
    assert "data:image/png;base64," in message.standalone_html()
    assert "Storage ✕ TLS 1.0" in message.text

    words = build_digest([_illustrated(factory, 1)], today=TODAY, with_pictures=False)
    assert (
        words.images == ()
        and "<img" not in words.html
        and "Storage ✕ TLS 1.0" in _words(words.html)
    )


def test_pictures_stay_within_the_size_of_a_message(factory, monkeypatch) -> None:
    items = [_illustrated(factory, number) for number in range(1, 5)]
    sharp = sum(len(image.content) for image in build_digest(items, today=TODAY).images)

    monkeypatch.setattr(pictures, "MAX_TOTAL_BYTES", sharp - 1)
    smaller = build_digest(items, today=TODAY).images
    assert len(smaller) == 4 and sum(len(image.content) for image in smaller) < sharp

    monkeypatch.setattr(pictures, "MAX_TOTAL_BYTES", len(smaller[0].content))
    message = build_digest(items, today=TODAY)
    assert len(message.images) == 1 and _words(message.html).count("Storage ✕ TLS 1.0") == 3


def test_no_more_pictures_are_drawn_than_fit(factory, monkeypatch) -> None:
    drawn = []

    def render(svg: str, width: int, language: str) -> bytes:
        drawn.append(width)
        return b"x" * 40

    monkeypatch.setattr(pictures, "render_png", render)
    monkeypatch.setattr(pictures, "MAX_TOTAL_BYTES", 100)
    reports = [_illustrated(factory, number).report for number in range(1, 21)]
    assert list(pictures.draw_pictures(reports)) == [("1", "F1"), ("2", "F1")]
    assert len(drawn) == 3 * len(pictures.SCALES)  # each scale stops at the first that is too much


def test_the_layout_survives_clients_without_style_support(factory) -> None:
    html = build_digest([_item(factory, 1)], today=TODAY).html
    assert '<!--[if mso]><table role="presentation"' in html
    assert "max-width:828px" in html and 'lang="ko"' in html
    body = re.sub(r"(?s)<!--.*?-->", "", html.split("</head>", 1)[1])
    unstyled = [
        tag for tag in re.findall(r"<(?:p|h1|h2|h3|td)\b[^>]*>", body) if "style=" not in tag
    ]
    assert unstyled == []
    # White paper and the fonts of the reports, for clients that drop the style sheet too.
    assert "background-color:#ffffff" in html
    assert body.count("font-family:'Noto Sans KR','Apple SD Gothic Neo'") == 2
    assert len(re.findall("font-family", body)) == 2
    assert "word-break:keep-all" in body
    assert "keep-all" not in build_digest([_item(factory, 1)], language="ja", today=TODAY).html


def test_stories_follow_the_width_of_the_pane_and_stand_in_a_table_in_outlook(factory) -> None:
    html = build_digest([_quiet(factory, number) for number in range(1, 5)], today=TODAY).html
    others = re.sub(r"(?s)<!--\[if mso\]>.*?<!\[endif\]-->", "", html)
    outlook = re.sub(r"<!--\[if mso\]>|<!\[endif\]-->", "", html)

    # Without a style sheet and without a media query, which sees the window instead of the pane.
    assert '<div style="columns:186px 3;' in others.split("<body", 1)[1]
    assert outlook.count('<td width="33%"') == 3 and 'width="33%"' not in others
    for page in (others, outlook):
        for tag in ("table", "tr", "td", "div"):
            assert len(re.findall(rf"<{tag}\b", page)) == page.count(f"</{tag}>")


def test_what_can_be_opened_stays_out_of_sight_where_it_would_not_work(factory) -> None:
    shares = [SubscriptionShare(id=str(at), name=f"sub-{at}", resources=9) for at in range(8)]
    large = factory.group([], subscriptions=shares, subscription_count=8, complete=False)
    items = [_item(factory, 1, impact_groups=[large]), _rated(_item(factory, 2), "low")]
    html = build_digest(items, today=TODAY).html
    body = html.split("<body", 1)[1]

    # Outlook on Windows would print a check box as text, the new Outlook drops <details> entirely.
    assert body.count("<input") == 2 and "<input" not in _EXTRAS.sub("", body)
    assert "<details" not in html
    # An app that drops the style sheet shows nothing of it, because nothing would react there.
    parts = re.findall(r'<[^>]*class="az-(?:in|open|name|panel)"[^>]*>', body)
    assert len(parts) == 8 and all('style="display:none"' in part for part in parts)

    # Outlook ignores a state such as :checked behind a class name.
    [sheet] = [extra for extra in _EXTRAS.findall(html) if "<style" in extra]
    rules = re.sub(r"(?s)/\*.*?\*/", "", sheet)
    states = re.findall(r"(\S*):(?:checked|hover|focus-visible)", rules)
    assert states and set(states) <= {"input", "a", "tr"}


def test_the_pictures_of_the_first_reports_move_as_far_as_there_is_room(
    factory, monkeypatch
) -> None:
    way = {
        "kind": "route",
        "start": {"name": "VM", "object": "server"},
        "destination": {"name": "Vault", "object": "cloud"},
        "routes": [{"name": "Backup", "through": [], "state": "new"}],
    }
    figure = Figure(id="F1", kind="scene", title="다른 구독으로 백업", scene=way)
    items = [
        _item(factory, number, body="본문\n\n[[F1]]", figures=[figure]) for number in (1, 2, 3)
    ]

    def moving() -> list[bool]:
        return [b"acTL" in image.content for image in build_digest(items, today=TODAY).images]

    assert moving() == [True, True, True]
    first = build_digest(items, today=TODAY).images[0].content
    monkeypatch.setattr(pictures, "MOTION_BYTES", len(first))
    assert moving() == [True, False, False]
    # Motion never costs a picture: a full message carries all of them, but they stand still.
    monkeypatch.setattr(pictures, "MOTION_BYTES", 0)
    still = sum(len(image.content) for image in build_digest(items, today=TODAY).images)
    monkeypatch.setattr(pictures, "MOTION_BYTES", 10**9)
    monkeypatch.setattr(pictures, "MAX_TOTAL_BYTES", still)
    assert moving() == [False, False, False]


class _Transport:
    def __init__(self, *outcomes, images=True):
        self.outcomes = list(outcomes)
        self.payloads = []
        self.images = images
        self.active = 0
        self.gate = asyncio.Event()
        self.gate.set()

    async def carries_images(self):
        return self.images

    async def send(self, payload):
        self.payloads.append(payload)
        self.active += 1
        await self.gate.wait()
        self.active -= 1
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
    get_settings.cache_clear()

    def build(*outcomes) -> tuple[EmailService, _Transport]:
        service = EmailService()
        service._transport = transport = _Transport(*outcomes)
        return service, transport

    return build


@pytest.mark.asyncio
async def test_only_a_refused_message_is_sent_again(mail, factory, monkeypatch) -> None:
    monkeypatch.setattr("src.email.service.RETRY_DELAYS_S", {429: (0,)})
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
async def test_a_throttled_mailbox_is_waited_for(mail, factory, monkeypatch) -> None:
    waits, sleep = [], asyncio.sleep

    async def wait(seconds: float) -> None:
        if seconds >= 1:
            waits.append(seconds)
        await sleep(0)

    monkeypatch.setattr("src.email.service.asyncio.sleep", wait)
    items = [_item(factory, 1)]
    busy = MailTransportError("busy", 429)
    service, transport = mail(MailTransportError("busy", 429, retry_after=17), busy, {"id": "m1"})
    assert await service.send_digest(items, recipient="a@example.com")
    assert waits == [17, 60] and len(transport.payloads) == 3

    # A mailbox that never recovers does not hold up the run for the rest of the day.
    monkeypatch.setattr("src.email.service.PATIENCE_S", 20)
    service, transport = mail(busy)
    assert not await service.send_digest(items, recipient="a@example.com")
    assert len(transport.payloads) == 1 and service.last_delivery_error["status_code"] == 429


@pytest.mark.asyncio
async def test_the_mailbox_gets_four_messages_at_a_time(mail, factory) -> None:
    service, transport = mail(*({"id": str(number)} for number in range(9)))
    transport.gate.clear()
    items = [_item(factory, 1)]
    sending = asyncio.gather(
        *(service.send_digest(items, recipient=f"{number}@example.com") for number in range(9))
    )

    async def four_are_under_way() -> None:
        while transport.active < 4:
            await asyncio.sleep(0.001)

    await asyncio.wait_for(four_are_under_way(), 10)
    await asyncio.sleep(0.05)  # time for a fifth one to start
    assert transport.active == 4
    transport.gate.set()
    assert all(await sending) and len(transport.payloads) == 9


@pytest.mark.asyncio
async def test_a_message_refused_for_its_pictures_is_sent_with_words(mail, factory) -> None:
    refused = MailTransportError("too large", 413, content_refused=True)
    service, transport = mail(refused, {"id": "m1"})
    assert await service.send_digest([_illustrated(factory, 1)], recipient="a@example.com")

    first, second = transport.payloads
    [attachment] = first["attachments"]
    assert attachment["contentId"] in first["content"]["html"]
    assert attachment["contentType"] == "image/png" and attachment["contentInBase64"]
    assert "attachments" not in second and "cid:" not in second["content"]["html"]

    # Without pictures there is nothing left to change.
    service, transport = mail(MailTransportError("bad", 400, content_refused=True))
    assert not await service.send_digest([_item(factory, 1)], recipient="a@example.com")
    assert len(transport.payloads) == 1


@pytest.mark.asyncio
async def test_a_relay_that_drops_images_gets_none(mail, factory) -> None:
    service, transport = mail({"id": "m1"})
    transport.images = False
    assert await service.send_digest([_illustrated(factory, 1)], recipient="a@example.com")
    assert "attachments" not in transport.payloads[0]
    assert "cid:" not in transport.payloads[0]["content"]["html"]


@pytest.mark.asyncio
async def test_without_mail_settings_the_digest_is_printed(monkeypatch, capsys, factory) -> None:
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv("MAIL_ENABLED", "false")
    get_settings.cache_clear()
    assert await EmailService().send_digest([_item(factory, 1)])
    assert "소식 1" in capsys.readouterr().out
    assert not await EmailService().send_digest([])
