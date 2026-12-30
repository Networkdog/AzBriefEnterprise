"""Rendering of reports: safe markup, readable figures, and large impact groups."""

import html
import re
from datetime import date

import pytest

from src.agent.models import (
    AffectedResource,
    Figure,
    FigurePoint,
    FlowLane,
    FlowStep,
    SubscriptionShare,
)
from src.i18n.labels import get_labels
from src.report_html import (
    EMAIL,
    EMAIL_STYLES,
    WEB,
    font_stack,
    group_names,
    portal_query_url,
    render_actions,
    render_facts,
    render_figure,
    render_impact_groups,
    render_markdown,
    render_sections,
    render_text,
    safe_link,
)

LEARN = "https://learn.microsoft.com/en-us/azure/storage"
LABELS = get_labels("ko")


def _text(markup: str) -> str:
    markup = re.sub(r'<p style="margin:0;font-size:1px[^>]*>&nbsp;</p>', "", markup)  # space
    markup = re.sub(r'<span class="az-tip"[^>]*>(.*?)</span>', r"\1", markup)  # part of a line
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", markup)).strip()


def test_model_and_document_text_cannot_add_markup_or_foreign_links() -> None:
    hostile = (
        "<img src=x onerror=alert(1)> [공식](https://learn.microsoft.com/a) "
        "[가짜](https://learn.microsoft.com.evil.example/) [코드](javascript:alert(1)) "
        "[계정](https://user:pass@learn.microsoft.com/) **`<b>`**"
    )
    markup = render_markdown(hostile, WEB)

    assert "<img" not in markup and "&lt;img" in markup
    assert re.findall(r'href="([^"]+)"', markup) == ["https://learn.microsoft.com/a"]
    assert "<code" in markup and "&lt;b&gt;" in markup


@pytest.mark.parametrize(
    "url",
    [
        "http://learn.microsoft.com/",
        "https://learn.microsoft.com:8443/",
        "https://learn.microsoft.com\\@evil.example/",
        "https://[broken/",
    ],
)
def test_only_plain_https_links_to_official_hosts_are_kept(url: str) -> None:
    assert safe_link(url) == ""


def test_markdown_blocks_and_figures_keep_their_order() -> None:
    markup = render_markdown(
        "### 제목\n\n첫 문장\n이어짐\n\n- 하나\n- 둘\n\n[[F1]]\n\n1. 먼저\n2. 다음\n\n"
        "| 열 | 값 |\n| --- | --- |\n| a | b |\n\n> 참고\n\n```\ncode <x>\n```",
        WEB,
        {"F1": "<figure-1>"},
    )
    order = ["<h3", "첫 문장 이어짐", "<ul", "<figure-1>", "<ol", "<table", "참고", "<pre"]
    positions = [markup.index(item) for item in order]
    assert positions == sorted(positions)
    assert "code &lt;x&gt;" in markup


@pytest.mark.parametrize(
    ("figure", "expected"),
    [
        (
            Figure(
                id="F1",
                kind="flow",
                title="연결",
                lanes=[
                    FlowLane(name="이전", steps=[FlowStep(label="요청"), FlowStep(label="허용")]),
                    FlowLane(name="이후", steps=[FlowStep(label="요청"), FlowStep(label="거부")]),
                ],
            ),
            "연결 이전 요청 &#8595; 허용 이후 요청 &#8595; 거부",
        ),
        (
            Figure(
                id="F1",
                kind="bars",
                title="한도",
                unit="GB",
                points=[
                    FigurePoint(label="이전", value=512),
                    FigurePoint(label="이후", value=1024),
                ],
            ),
            "한도 이전 &nbsp; 512 GB 이후 &nbsp; 1,024 GB",
        ),
        (
            Figure(
                id="F1",
                kind="timeline",
                title="일정",
                points=[FigurePoint(label="2027-02-01", detail="종료")],
            ),
            "일정 2027-02-01 종료",
        ),
    ],
)
def test_figures_are_drawn_from_tables_without_scripts(figure: Figure, expected: str) -> None:
    for theme in (WEB, EMAIL):
        markup = render_figure(figure, LABELS, theme, "ko")
        assert _text(markup) == expected
        assert "<svg" not in markup and "<script" not in markup


def test_images_come_from_official_hosts_and_email_links_to_vector_images() -> None:
    def figure(url: str) -> Figure:
        return Figure(
            id="F1", kind="image", title="구조", image_url=url, image_alt='"alt"', source_url=LEARN
        )

    mail = render_figure(figure(f"{LEARN}/a.png"), LABELS, EMAIL, "ko")
    assert 'alt="&quot;alt&quot;"' in mail
    assert 'width="540"' in mail  # Outlook takes a percentage of the size of the file
    assert "<img" in render_figure(figure(f"{LEARN}/a.svg"), LABELS, WEB, "ko")
    vector = render_figure(figure(f"{LEARN}/a.svg"), LABELS, EMAIL, "ko")
    assert "<img" not in vector and "그림 열기" in vector
    assert render_figure(figure("https://evil.example/a.png"), LABELS, WEB, "ko") == ""


def _scene_figure(stays: str = "인바운드 규칙") -> Figure:
    scene = {
        "kind": "swap",
        "stays": stays,
        "incoming": {"name": "Service Tag", "object": "cloud", "state": "new"},
        "outgoing": {"name": "IP 대역 <목록>", "object": "document"},
        "by": "Microsoft가 반영",
    }
    return Figure(id="F2", kind="scene", title="규칙 안의 주소가 바뀝니다", scene=scene)


def test_a_scene_is_a_drawing_on_the_web_and_an_attached_image_in_mail() -> None:
    figure = _scene_figure()
    web = render_figure(figure, LABELS, WEB, "ko")
    assert '<svg xmlns="http://www.w3.org/2000/svg"' in web and "Service Tag</text>" in web
    assert "&lt;목록&gt;" in web and "style=" not in web  # allowed by the policy of the page

    mail = render_figure(figure, LABELS, EMAIL, "ko", {"F2": "cid:1-f2@azbrief"})
    assert '<img src="cid:1-f2@azbrief" width="540"' in mail and "<svg" not in mail
    assert "인바운드 규칙: IP 대역 &lt;목록&gt; → Service Tag" in mail  # text alternative


def test_a_scene_without_a_picture_is_told_in_words(factory) -> None:
    told = "인바운드 규칙: IP 대역 <목록> → Service Tag"
    mail = render_figure(_scene_figure(), LABELS, EMAIL, "ko", {})
    assert "<img" not in mail and told in html.unescape(_text(mail))
    too_long = _scene_figure("마이그레이션 이후로 아무도 손대지 않은 인바운드 허용 규칙 전체")
    assert "<svg" not in render_figure(too_long, LABELS, WEB, "ko")

    report = factory.report(body="본문\n\n[[F2]]", figures=[_scene_figure()])
    assert told in render_text(report, LABELS)


def test_small_groups_list_resources_by_owner_large_groups_list_subscriptions(factory) -> None:
    tags = '{"workload": "주문", "env": "prod"}'
    resources = [
        factory.resource("stlegacy", "prod-order", minimumTls="TLS1_0", tags=tags),
        factory.resource("stother", "dev-order"),
    ]
    markup = render_impact_groups([factory.group(resources)], LABELS, WEB)
    assert (
        "prod-order 1개 stlegacy minimumTls: TLS1_0 · tags: workload=주문, env=prod "
        "리소스 그룹 rg-prod-order dev-order 1개 stother" in _text(markup)
    )
    assert "https://portal.azure.com/#resource/subscriptions/" in markup

    shares = [
        SubscriptionShare(id=str(number), name=f"sub-prd-app{number:03d}", resources=900 - number)
        for number in range(700)
    ]
    large = factory.group(
        [factory.resource("stfirst", "sub-prd-app000").model_copy(update={"subscription_id": "0"})],
        resource_count=123_456,
        subscription_count=700,
        subscriptions=shares,
        complete=False,
    )
    for theme in (WEB, EMAIL):
        text = _text(
            render_impact_groups([large], LABELS, theme, lambda found: f"LINK-{found[0].id}")
        )
        assert (
            "TLS 1.0 허용: 2027년 2월 1일부터 연결 거부 구독 700개 123,456개 구독(워크로드)" in text
        )
        assert "sub-prd-app000 stfirst 외 899개 900개" in text
        assert f"이 밖에 구독 {700 - theme.listed_subscriptions}개가 더 있습니다." in text
        assert text.count("LINK-G1") == 1


def _shares(*counts: tuple[str, int]) -> list[SubscriptionShare]:
    return [SubscriptionShare(id=name, name=name, resources=count) for name, count in counts]


def test_kinds_of_impact_are_added_up_for_every_subscription(factory) -> None:
    def group(name: str, **changes):
        return factory.group([], name, complete=False, **changes)

    groups = [
        group(
            "G1",
            label="Java 11: 9월까지 이전",
            resource_count=50,
            subscription_count=2,
            subscriptions=_shares(("sub-dev-crm", 40), ("sub-prd-pay", 10)),
        ),
        group(
            "G2",
            label="Java 17: 9월까지 이전",
            resource_count=25,
            subscription_count=2,
            subscriptions=_shares(("sub-prd-pay", 5), ("sub-prd-order", 20)),
        ),
    ]
    text = _text(render_impact_groups(groups, LABELS, EMAIL, lambda found: f"LINK-{len(found)}"))

    assert "Java 11: 9월까지 이전 구독 2개 50개 Java 17: 9월까지 이전 구독 2개 25개" in text
    # Production first although another subscription holds more, then the larger number.
    assert text.endswith(
        "구독(워크로드) 운영 먼저, 많은 순 해당 리소스 "
        "sub-prd-order Java 17: 20개 20개 sub-prd-pay Java 11: 10개 · Java 17: 5개 15개 "
        "sub-dev-crm Java 11: 40개 40개 LINK-2"
    )


@pytest.mark.parametrize(
    "labels, names",
    [
        (
            ["Java 17 (Linux): 9월까지 이전", "Java 8：9월까지 이전"],
            ["Java 17", "Java 8"],
        ),
        (["앱 (Linux): 확인", "앱 (Windows): 확인"], ["앱 (Linux)", "앱 (Windows)"]),
        (["Linux Function App: 확인", "Windows Function App: 확인"], ["Linux", "Windows"]),
        (["앱: 이전", "앱: 확인"], ["앱: 이전", "앱: 확인"]),
        (["가" * 50], ["가" * 40 + "…"]),
    ],
)
def test_groups_are_named_as_briefly_as_they_can_be_told_apart(factory, labels, names) -> None:
    groups = [factory.group([], f"G{at}", label=label) for at, label in enumerate(labels)]
    assert list(group_names(groups).values()) == names


def test_stages_stand_in_the_same_order_in_every_group(factory) -> None:
    for stg, dev in ((9, 1), (1, 9)):
        shares = _shares(
            *(
                (f"sub-{stage}-app{number}", count)
                for stage, count in (("stg", stg), ("dev", dev), ("prd", 2))
                for number in range(3)
            )
        )
        group = factory.group([], subscriptions=shares, subscription_count=9, complete=False)
        text = _text(render_impact_groups([group], LABELS, EMAIL))
        assert f"prd 6개, stg {stg * 3}개, dev {dev * 3}개 · 구독 9개" in text


def test_words_that_belong_together_stay_on_one_line() -> None:
    title = render_markdown("### Java 25 이전은 인증·연결 설정부터", EMAIL)
    assert "Java\u00a025 이전은 " in title and ">인증·연결</span>" in title
    long = "소프트웨어정의·네트워크장비와 App Service·Azure Functions, Java 8·11·17"
    assert "<span" not in render_markdown(long, EMAIL)
    # A short noun stays with the word it depends on; other words may begin a line.
    kept = render_markdown(
        "구독 간 백업을 할 수 있는 만큼 전 구간에서 간격을 정한 뒤에 확인", EMAIL
    )
    assert (
        "구독\u00a0간 백업을 할\u00a0수 있는 만큼\u00a0전 구간에서 간격을 정한\u00a0뒤에 확인"
        in kept
    )


def test_a_resource_in_two_groups_is_not_added_up(factory) -> None:
    shared = factory.resource("stboth", "prod-order")
    share = SubscriptionShare(id=shared.subscription_id, name="prod-order", resources=20)
    options = dict(resource_count=20, complete=False, subscriptions=[share])
    groups = [
        factory.group([shared], name, label=f"영향 {name}", **options) for name in ("G1", "G2")
    ]
    text = _text(render_impact_groups(groups, LABELS, WEB))
    assert "40개" not in text and text.count("prod-order stboth 외 19개 20개") == 2


def test_facts_name_the_day_the_resources_and_the_effect(factory) -> None:
    text = _text(render_facts(factory.report(), LABELS, EMAIL, date(2026, 12, 24), "medium"))
    assert text == (
        "기한 2027년 2월 1일 D-39 해당 리소스 1개 구독 1개 "
        "영향도 높음 중요성 높음, 직무연관성 보통"
    )
    unclear = factory.report(
        impact_groups=[], relevance="unknown", actions=[], category="preview", effective_date=""
    )
    assert _text(render_facts(unclear, LABELS, WEB, date(2026, 12, 24))).startswith(
        "해당 리소스 확인 필요"
    )


def test_every_rating_explains_itself_to_the_mouse(factory) -> None:
    for language in ("ko", "en", "ja"):
        found = []
        for level in ("high", "medium", "low"):
            report = factory.report(importance=level, impact_level=level)
            facts = render_facts(report, get_labels(language), EMAIL, date(2026, 12, 24), level)
            found.append(re.findall(r'class="az-tip" title="([^"]+)"', facts))
        # Impact and importance tell what their level means, the relevance what it is based on.
        impact, importance, relevance = zip(*found)
        assert len(set(impact)) == len(set(importance)) == 3 and len(set(relevance)) == 1


def test_further_subscriptions_can_be_opened_in_a_mail(factory) -> None:
    shares = _shares(*((f"sub-prd-app{number:03d}", 900 - number) for number in range(700)))
    group = factory.group([], subscriptions=shares, subscription_count=700, complete=False)
    mail = render_impact_groups([group], LABELS, EMAIL)
    listed, further = mail.split('class="az-scroll"', 1)
    assert "sub-prd-app004" in listed and "sub-prd-app005" not in listed
    assert further.count("<tr>") == 15 and "sub-prd-app005" in further
    assert "다음 구독 15개 펼치기" in _text(listed)
    # The page has a search over all of them instead.
    assert "az-scroll" not in render_impact_groups([group], LABELS, WEB)


def test_mails_use_no_other_font_and_nothing_that_word_ignores(factory) -> None:
    assert font_stack("ko").startswith("'Noto Sans KR','Apple SD Gothic Neo'")
    assert not [name for name, style in EMAIL_STYLES.items() if "font-family" in style]
    group = factory.group([factory.resource("stlegacy")])
    figures = [_scene_figure()]
    report = factory.report(body="`code`\n\n[[F2]]", figures=figures, impact_groups=[group])
    sections = render_sections(report, LABELS, EMAIL, pictures={"F2": "cid:1-f2@azbrief"})
    mail = "".join(section for _, _, section in sections)
    assert "<code" not in mail  # Outlook sets it in Courier New
    assert not re.findall(r"<(?:span|strong)[^>]*display:block", mail)
    assert not re.findall(r"<table[^>]*style=\"[^\"]*margin", mail)


def test_an_action_names_its_target_or_the_size_of_a_large_group(factory) -> None:
    few = _text(render_actions(factory.report(), LABELS, WEB))
    assert few.startswith("최소 TLS 버전을 1.2로 상향 대상 prod-order / stlegacy")

    group = factory.group([factory.resource(f"st{number}") for number in range(9)])
    many = _text(render_actions(factory.report(impact_groups=[group]), LABELS, WEB))
    assert "대상 TLS 1.0 허용: 9개" in many


def test_the_heading_names_a_common_deadline_and_every_task_its_own(factory) -> None:
    def headings(*deadlines: str) -> tuple[str, str]:
        action = factory.report().actions[0]
        actions = [action.model_copy(update={"deadline": day}) for day in deadlines]
        report = factory.report(actions=actions)
        [found] = [part for part in render_sections(report, LABELS, WEB) if part[0] == "actions"]
        return found[1], _text(found[2])

    heading, text = headings("2027-02-01", "2027-02-01")
    assert heading == "2027년 2월 1일까지 할 일" and "기한" not in text and "2. 최소" in text
    heading, text = headings("2027-02-01", "2027-03-01")
    assert heading == "할 일" and "기한 2027년 2월 1일" in text and "기한 2027년 3월 1일" in text


def test_empty_sections_are_left_out_and_text_carries_the_same_facts(factory) -> None:
    report = factory.report(open_questions=[], references=[])
    anchors = [anchor for anchor, _, _ in render_sections(report, LABELS, EMAIL)]
    assert anchors == ["article", "environment", "actions"]

    text = render_text(report, LABELS)
    for fact in ("prod-order / stlegacy", "기한: 2027년 2월 1일", "최소 TLS 버전을 1.2로 상향"):
        assert fact in text
    assert "###" not in text and "[[F" not in text


def test_a_query_that_outlook_would_truncate_gets_no_link() -> None:
    assert portal_query_url("Resources | take 1").endswith("/query/Resources%20%7C%20take%201")
    assert portal_query_url("Resources | where name == '" + "가" * 400 + "'") == ""


def test_resource_display_name_falls_back_to_the_id() -> None:
    assert AffectedResource(name="vm1", subscription_id="s-1").display_name == "s-1 / vm1"
    assert AffectedResource(name="vm1").display_name == "vm1"
