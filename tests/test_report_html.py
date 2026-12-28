"""Rendering of reports: safe markup, readable figures, and large impact groups."""

import re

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
    WEB,
    portal_query_url,
    render_actions,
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
        markup = render_figure(figure, LABELS, theme)
        assert _text(markup) == expected
        assert "<svg" not in markup and "<script" not in markup


def test_images_come_from_official_hosts_and_email_links_to_vector_images() -> None:
    def figure(url: str) -> Figure:
        return Figure(
            id="F1", kind="image", title="구조", image_url=url, image_alt='"alt"', source_url=LEARN
        )

    assert 'alt="&quot;alt&quot;"' in render_figure(figure(f"{LEARN}/a.png"), LABELS, EMAIL)
    assert "<img" in render_figure(figure(f"{LEARN}/a.svg"), LABELS, WEB)
    vector = render_figure(figure(f"{LEARN}/a.svg"), LABELS, EMAIL)
    assert "<img" not in vector and "그림 열기" in vector
    assert render_figure(figure("https://evil.example/a.png"), LABELS, WEB) == ""


def test_small_groups_list_owner_and_resource_large_groups_list_subscriptions(factory) -> None:
    small = factory.group([factory.resource("stlegacy", "prod-order")])
    markup = render_impact_groups([small], LABELS, WEB)
    assert "prod-order / stlegacy" in _text(markup)
    assert "minimumTls: TLS1_0" in markup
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
        text = _text(render_impact_groups([large], LABELS, theme, lambda group: f"LINK-{group.id}"))
        assert "리소스 123,456개 · 구독 700개" in text
        assert "sub-prd-app000 900 stfirst" in text
        assert f"이 밖에 구독 {700 - theme.listed_subscriptions}개가 더 있습니다." in text
        assert text.count("LINK-G1") == 1


def test_an_action_names_its_target_or_the_size_of_a_large_group(factory) -> None:
    few = _text(render_actions(factory.report(), LABELS, WEB))
    assert "대상: prod-order / stlegacy" in few

    group = factory.group([factory.resource(f"st{number}") for number in range(9)])
    many = _text(render_actions(factory.report(impact_groups=[group]), LABELS, WEB))
    assert f"대상: {group.label} (리소스 9개 · 구독 1개)" in many


def test_empty_sections_are_left_out_and_text_carries_the_same_facts(factory) -> None:
    report = factory.report(open_questions=[], references=[])
    anchors = [anchor for anchor, _, _ in render_sections(report, LABELS, EMAIL)]
    assert anchors == ["article", "environment", "actions"]

    text = render_text(report, LABELS)
    for fact in ("prod-order / stlegacy", "기한: 2027-02-01", "최소 TLS 버전을 1.2로 올립니다."):
        assert fact in text
    assert "###" not in text and "[[F" not in text


def test_a_query_that_outlook_would_truncate_gets_no_link() -> None:
    assert portal_query_url("Resources | take 1").endswith("/query/Resources%20%7C%20take%201")
    assert portal_query_url("Resources | where name == '" + "가" * 400 + "'") == ""


def test_resource_display_name_falls_back_to_the_id() -> None:
    assert AffectedResource(name="vm1", subscription_id="s-1").display_name == "s-1 / vm1"
    assert AffectedResource(name="vm1").display_name == "vm1"
