"""Draft ids become links and images, checks catch what sources do not support."""

import json

import pytest

from src.agent.checks import command_problem, finalize, find_issues
from src.agent.documents import Document, DocumentLibrary, Visual
from src.agent.models import ActionItem, Figure, FigurePoint, FlowLane, FlowStep, Reference
from src.agent.research import ResearchNotes
from src.agent.writing import (
    Draft,
    apply_translation,
    describe_group,
    place_figures,
    to_report,
    translation_request,
)

BASE = "https://learn.microsoft.com/en-us/azure"
BODY = (
    f"### 연결이 거부됩니다\n\n[변경 일정]({BASE}/tls)이 나왔습니다. "
    + "Storage는 2027년 2월 1일부터 TLS 1.0 연결을 거부합니다. " * 8
    + "\n\n### 클라이언트를 먼저 바꿉니다\n\n"
    + "오래된 라이브러리는 TLS 1.2를 협상하지 못합니다. " * 6
)
SOURCES = "TLS 1.0 support ends on February 1, 2027. Requests above 500 MB fail."


def _draft(**changes) -> Draft:
    values = dict(
        headline="Storage가 TLS 1.0 연결을 받지 않습니다.",
        summary="2027년 2월 1일부터 TLS 1.0 클라이언트는 접속하지 못합니다.",
        body="### 달라지는 점\n\n연결이 [2027년 2월부터 거부됩니다](D1). [[F1]] 근거 문서 [D1]\n\n"
        "예외는 없습니다([D1], [D9]). 미리 준비합니다(D1).",
        figures=[
            dict(
                id="F1",
                kind="image",
                title="흐름",
                caption="",
                image="V1",
                columns=[],
                rows=[],
                lanes=[],
                points=[],
                unit="",
            )
        ],
        environment="`prod-order / stlegacy`가 TLS 1.0을 허용합니다.",
        actions=[],
        open_questions=[],
        references=[dict(document="D1", note="종료 일정"), dict(document="D9", note="없는 문서")],
        category="retirement",
        importance="high",
        impact_level="high",
        effective_date="2027-02-01",
    )
    return Draft.model_validate({**values, **changes})


def _library(fakes) -> DocumentLibrary:
    library = DocumentLibrary(fakes.Learn({}))
    library.documents["D1"] = Document("D1", f"{BASE}/storage/tls", "TLS", 0, content="text")
    library.visuals["V1"] = Visual(
        "V1", f"{BASE}/storage/media/flow.png", "Handshake", "", "Flow", "D1"
    )
    return library


def _report(fakes, factory, draft: Draft):
    notes = ResearchNotes(
        documents=["D1"], relevance="relevant", findings=[], impact_groups=[], unknowns=[]
    )
    return to_report(
        draft,
        update=factory.update(),
        language="ko",
        library=_library(fakes),
        groups=[factory.group([factory.resource("stlegacy")])],
        notes=notes,
        trace_id="t",
    )


def test_ids_resolve_to_known_pages_and_unknown_ids_disappear(fakes, factory) -> None:
    report = _report(fakes, factory, _draft())

    assert f"[2027년 2월부터 거부됩니다]({BASE}/storage/tls)" in report.body
    assert "D1" not in report.body
    assert report.body.endswith("예외는 없습니다. 미리 준비합니다.")
    assert "\n\n[[F1]]\n\n" in report.body
    assert [figure.image_url for figure in report.figures] == [f"{BASE}/storage/media/flow.png"]
    assert [item.url for item in report.references] == [f"{BASE}/storage/tls"]
    assert not report.headline.endswith(".")


def test_an_id_used_as_a_word_becomes_the_title_of_its_page(fakes, factory) -> None:
    questions = ["지원 리전은 D1의 표에서 확인하십시오.", "D1 v3 크기를 쓰는지 확인하십시오."]
    report = _report(fakes, factory, _draft(open_questions=questions))

    assert report.open_questions == [
        f"지원 리전은 [TLS]({BASE}/storage/tls)의 표에서 확인하십시오.",
        questions[1],
    ]


def test_an_announced_retirement_stays_one(fakes, factory) -> None:
    assert _report(fakes, factory, _draft(category="sdk_tooling")).category == "retirement"


def test_figures_are_placed_once_and_never_forgotten() -> None:
    assert place_figures("A [[F1]] B\n\n[[F1]]\n\n[[F7]]", ["F1", "F2"]) == (
        "A\n\n[[F1]]\n\nB\n\n[[F2]]"
    )


def test_a_sound_report_passes_and_each_defect_is_named(factory) -> None:
    sound = factory.report(body=BODY, references=[Reference(title="TLS", url=f"{BASE}/tls")])
    assert find_issues(sound, SOURCES) == []

    def issues(**changes) -> str:
        return "\n".join(find_issues(sound.model_copy(update=changes), SOURCES))

    assert "2028-03" in issues(summary="2028년 3월부터 거부됩니다.")
    assert "'750 MB' does not appear" in issues(summary="750 MB까지 보냅니다.")
    assert "500 MB" not in issues(summary="500 MB까지 보냅니다.")
    assert "links no statement" in issues(body=BODY.replace("https://", "/"))
    assert "Name the subscription" in issues(environment="stlegacy가 TLS 1.0을 허용합니다.")
    assert "needs a call to action" in issues(actions=[])
    assert "actions must be empty" in issues(relevance="not_relevant")
    assert "where they look" in issues(actions=[], relevance="unknown")
    assert "Do not mention how" in issues(environment="Resource Graph에서 확인했습니다.")
    assert "의존명사 대신" in issues(summary="연결이 거부된다는 점입니다.")
    assert "Leave out the least important" in issues(body=BODY * 3)
    steps = ["클라이언트 라이브러리를 새 버전으로 올리고 검증 환경에서 연결을 시험합니다."] * 9
    long_action = sound.actions[0].model_copy(update={"steps": steps})
    assert "longer than two minutes" in issues(actions=[long_action] * 3)
    assert "Ids are not visible to the reader: D3" in issues(summary="자세한 내용은 D3에 있습니다.")


@pytest.mark.parametrize(
    ("sentence", "points_to_a_page"),
    [
        ("자세한 절차는 공식 문서에서 확인하십시오", True),
        ("설정 방법을 확인할 수 있습니다", True),
        ("전환 안내를 참고하십시오", True),
        ("앱 상태와 함수 동작을 확인합니다", False),
        ("예상 비용을 평가 보고서에서 확인합니다", False),
    ],
)
def test_only_a_link_that_sends_the_reader_away_is_returned(
    factory, sentence, points_to_a_page
) -> None:
    report = factory.report(
        body=f"{BODY}\n\n[{sentence}]({BASE}/tls).",
        references=[Reference(title="TLS", url=f"{BASE}/tls")],
    )
    assert bool(find_issues(report, SOURCES)) == points_to_a_page


def test_a_product_name_from_the_sources_is_not_taken_for_a_leaked_id(factory) -> None:
    report = factory.report(
        body=BODY,
        summary="Application Gateway V2는 계속 지원합니다.",
        references=[Reference(title="TLS", url=f"{BASE}/tls")],
    )
    assert find_issues(report, SOURCES + " Application Gateway V2 stays supported. [V2]") == []
    assert "V2" in find_issues(report, SOURCES + " [V2]")[0]


def test_what_a_rewrite_did_not_fix_is_removed_or_disclosed(factory) -> None:
    broken = factory.report(
        effective_date="2031-05-01",
        summary="요금이 37% 오릅니다.",
        body="### 제목\n\n본문\n\n[[F1]]",
        figures=[Figure(id="F1", kind="bars", title="빈 그림")],
        actions=[
            ActionItem(
                task="올립니다.", deadline="2030-01-01", targets=["G1", "G9"], command="rm x"
            )
        ],
    )
    report, changes = finalize(broken, SOURCES, "확인하지 못한 값: {values}")

    assert report.effective_date == ""
    assert report.figures == [] and "[[F1]]" not in report.body
    action = report.actions[0]
    assert (action.deadline, action.targets, action.command) == ("", ["G1"], "")
    assert action.command_withheld
    assert report.open_questions == ["확인하지 못한 값: 37%"]
    assert len(changes) == 4


def test_form_is_settled_without_asking_the_writer_again(factory) -> None:
    group = factory.group([factory.resource("psql-order", "shop-prod")])
    report = factory.report(
        body="### 제목\n디스크만 복제했고, VM은 켜지 않았습니다([복제 범위](https://learn.microsoft.com/a)). "
        "기존보다 [낮은 요금](https://learn.microsoft.com/b)이 적용됩니다. 그대로 쓰지 마세요.",
        environment="psql-order (shop-prod)은 공개되어 있습니다. 확장은 4월에 퇴역됩니다.",
        figures=[Figure(id="F1", kind="comparison", title="퇴역 기능별 경로", rows=[["은퇴일"]])],
        impact_groups=[group],
    )
    tidy, _ = finalize(report, report.model_dump_json(), "{values}")
    assert tidy.body == (
        "### 제목\n디스크만 복제했고, [VM은 켜지 않았습니다](https://learn.microsoft.com/a). "
        "기존보다 [낮은 요금](https://learn.microsoft.com/b)이 적용됩니다. 그대로 쓰지 마십시오."
    )
    assert tidy.environment.startswith("shop-prod / psql-order은")
    assert tidy.environment.endswith("확장은 4월에 지원이 종료됩니다.")


@pytest.mark.parametrize(
    ("command", "problem"),
    [
        ("az storage account update -n stlegacy -g rg-prod-order --min-tls-version TLS1_2", ""),
        ("az storage account update -n other -g rg-prod-order --min-tls-version TLS1_2", "unknown"),
        ("az storage account delete -n stlegacy -g rg-prod-order", "interrupts or deletes"),
        ("az storage account update -n <name> -g rg-prod-order", "placeholder"),
        ("az storage account list", "does not name"),
    ],
)
def test_commands_need_known_names_and_must_not_destroy(factory, command, problem) -> None:
    report = factory.report()
    action = report.actions[0].model_copy(update={"command": command})
    result = command_problem(action, report)
    assert problem in result if problem else result == ""


def test_a_command_for_many_resources_is_refused(factory) -> None:
    group = factory.group([factory.resource("one"), factory.resource("two")])
    report = factory.report(impact_groups=[group])
    action = report.actions[0].model_copy(update={"command": "az storage account update -n one"})
    assert "single resource" in command_problem(action, report)


def test_the_writer_sees_size_distribution_and_owners_of_a_large_group(factory) -> None:
    resources = [
        factory.resource(f"st{number}", f"sub-{'prd' if number % 4 else 'dev'}-app{number:02d}")
        for number in range(20)
    ]
    text = describe_group(factory.group(resources))

    assert (
        "[G1] TLS 1.0 허용: 2027년 2월 1일부터 연결 거부: 20 resource(s) in 20 subscription(s)"
        in text
    )
    assert "prd 15, dev 5" in text
    assert "and 12 more subscriptions" in text
    assert "sub-dev-app00 / st0 (minimumTls=TLS1_0)" in text


def test_translation_keeps_facts_and_rejects_a_different_structure(factory) -> None:
    figure = Figure(
        id="F1",
        kind="flow",
        title="연결",
        lanes=[FlowLane(name="이후", steps=[FlowStep(label="요청"), FlowStep(label="거부")])],
        points=[FigurePoint(label="a", value=3)],
    )
    report = factory.report(body="### 제목\n\n본문\n\n[[F1]]", figures=[figure])
    prompt = translation_request(report, "en")
    article = prompt.split("## Article\n", 1)[1].split("\n\n## Impact group labels", 1)[0]
    data = json.loads(article)
    data.update(
        headline="Storage rejects TLS 1.0",
        body="### Title\n\nText\n\n[[F1]]",
        open_questions=["TLS 1.0 allowed: connections fail from 1 February 2027"],
    )
    data["actions"][0].update(task="Raise the minimum TLS version.", deadline="1999-01-01")

    translated = apply_translation(report, Draft.model_validate(data), "en")

    assert translated.language == "en"
    assert translated.headline == "Storage rejects TLS 1.0"
    assert translated.impact_groups[0].label.startswith("TLS 1.0 allowed")
    assert translated.impact_groups[0].resources == report.impact_groups[0].resources
    assert translated.actions[0].task == "Raise the minimum TLS version."
    assert translated.actions[0].deadline == "2027-02-01"

    data["body"] = "The figure is gone"
    with pytest.raises(ValueError, match="structure"):
        apply_translation(report, Draft.model_validate(data), "en")
