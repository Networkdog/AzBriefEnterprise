"""Draft ids become links, checks catch what sources do not support."""

import json

import pytest

from src.agent.checks import (
    as_title,
    command_problem,
    finalize,
    find_issues,
    heading_issues,
    tidy_text,
    title_issues,
)
from src.agent.documents import Document, DocumentLibrary
from src.agent.models import ActionItem, Figure, Reference
from src.agent.research import ResearchNotes
from src.agent.writing import (
    Draft,
    apply_translation,
    describe_group,
    describe_groups,
    linked_words,
    to_report,
    translation_problems,
    translation_request,
)

BASE = "https://learn.microsoft.com/en-us/azure"
BODY = (
    f"### 연결 거부 시점\n\n[변경 일정]({BASE}/tls)이 나왔습니다. "
    + "Storage는 2027년 2월 1일부터 TLS 1.0 연결을 거부합니다. " * 8
    + "\n\n### 클라이언트 교체가 먼저\n\n"
    + "오래된 라이브러리는 TLS 1.2를 협상하지 못합니다. " * 6
)
SOURCES = "TLS 1.0 support ends on February 1, 2027. Requests above 500 MB fail."


def _draft(**changes) -> Draft:
    values = dict(
        headline="Storage의 TLS 1.0 연결 중단.",
        summary="2027년 2월 1일부터 TLS 1.0 클라이언트는 접속하지 못합니다.",
        body="### 달라지는 점\n\n연결이 [2027년 2월부터 거부됩니다](D1). 근거 문서 [D1]\n\n[[F1]]\n\n"
        "예외는 없습니다([D1], [D9]). 미리 준비합니다(D1).",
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
    assert "[[F1]]" not in report.body and report.figures == []  # the illustrator adds figures
    assert [item.url for item in report.references] == [f"{BASE}/storage/tls"]
    assert not report.headline.endswith(".")


@pytest.mark.parametrize(
    "label, language, words",
    [
        ("정식 지원 중인 Java 25는 2029년 5월까지 지원됩니다", "ko", "2029년 5월까지 지원됩니다"),
        ("보안 업데이트가 중단됩니다", "ko", ""),
        ("복구 지점을 백업 전용 구독에 있는 vault에 보관합니다", "ko", "vault에 보관합니다"),
        (
            "복제본을 같은 리전이나 다른 Azure 리전에 둘 수 있습니다",
            "ko",
            "Azure 리전에 둘 수 있습니다",
        ),
        (
            "구독마다 먼저 `Register feature Ipv6` 명령으로 등록",
            "ko",
            "`Register feature Ipv6` 명령으로 등록",
        ),
        ("Every plan is supported until the end of May 2029", "en", "until the end of May 2029"),
        ("すべてのプランが対象で、2029年5月末までサポートされます", "ja", ""),
    ],
)
def test_only_the_end_of_a_long_statement_is_linked(label, language, words) -> None:
    lead, linked = linked_words(label, language)
    assert lead + linked == label and linked == (words or label)


def test_a_statement_with_several_sources_links_to_the_first(fakes, factory) -> None:
    body = "### 제목\n\n[거부됩니다](D1, D9). [표에 없습니다][D1]. 근거 [D1][D9]."
    page = f"{BASE}/storage/tls"
    assert _report(fakes, factory, _draft(body=body)).body == (
        f"### 제목\n\n[거부됩니다]({page}). [표에 없습니다]({page}). 근거."
    )


def test_an_id_used_as_a_word_becomes_the_title_of_its_page(fakes, factory) -> None:
    questions = ["지원 리전은 D1의 표에서 확인하십시오.", "D1 v3 크기를 쓰는지 확인하십시오."]
    report = _report(fakes, factory, _draft(open_questions=questions))

    assert report.open_questions == [
        f"지원 리전은 [TLS]({BASE}/storage/tls)의 표에서 확인하십시오.",
        questions[1],
    ]


def test_an_announced_retirement_stays_one(fakes, factory) -> None:
    assert _report(fakes, factory, _draft(category="sdk_tooling")).category == "retirement"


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
        ("갱신하는 방식은 여기에서 확인할 수 있습니다", True),
        ("종료 일정은 [언어 지원 정책](url)에 명시돼 있습니다", True),
        ("[복제본의 구성과 동작](url)도 함께 확인할 수 있습니다", True),
        ("설정은 [OS별 변경 절차](url)에 따라 진행합니다", True),
        ("현재 값은 서버의 [Connectivity 설정](url)에서 확인할 수 있습니다", False),
        ("[OS별 변경 절차](url)에 따라 런타임을 바꾼 뒤 함수를 시험합니다", False),
    ],
)
def test_only_a_link_that_sends_the_reader_away_is_returned(
    factory, sentence, points_to_a_page
) -> None:
    url = f"{BASE}/tls"
    linked = sentence.replace("(url)", f"({url})") if "](" in sentence else f"[{sentence}]({url})"
    report = factory.report(
        body=f"{BODY}\n\n{linked}.", references=[Reference(title="TLS", url=url)]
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


@pytest.mark.parametrize(
    ("sentence", "title"),
    [
        ("Java 8 지원이 종료됩니다.", "Java 8 지원이 종료됨"),
        ("코드와 버전을 함께 옮깁니다", "코드와 버전을 함께 옮김"),
        ("변경할 앱이 없습니다", "변경할 앱이 없음"),
        ("절차가 쉽습니다", "절차가 쉬움"),
        ("요금이 줄어듭니다", "요금이 줄어듦"),
        ("Service Tag를 쓴다", "Service Tag를 씀"),
        ("설정은 적용되지 않는다", "설정은 적용되지 않음"),
        ("Java 25로 이전하십시오", "Java 25로 이전"),
        ("설정을 바꾸세요", "설정을 바꾸기"),
    ],
)
def test_a_sentence_becomes_a_title_without_losing_a_word(sentence, title) -> None:
    assert title_issues([sentence], "ko")
    assert as_title(sentence, "ko") == title and not title_issues([title], "ko")


@pytest.mark.parametrize(
    "title",
    [
        "Java 8 지원 종료",
        "앱 실행은 유지, 보안 업데이트는 중단",
        "설정 변경 불필요",
        "바다",
        "Java 25",
    ],
)
def test_a_title_is_left_alone(title) -> None:
    assert not title_issues([title], "ko") and as_title(title, "ko") == title


@pytest.mark.parametrize(
    "sentence, title",
    [
        ("Support for Java 8 ends in May", "End of support for Java 8 in May"),
        ("IPv6 inspection requires a v2 gateway", "IPv6 inspection for v2 gateways only"),
        ("App settings stay the same", "No change to app settings"),
        ("Apps are not affected", "Keep apps that are still on Java 8 out of production"),
        ("Clients can fall back", "TLS between front ends and workers"),
    ],
)
def test_an_english_title_has_no_verb_behind_its_subject(sentence, title) -> None:
    assert title_issues([sentence], "en") and not title_issues([title], "en")


def test_every_title_of_a_draft_is_checked_and_none_is_published_as_a_sentence(factory) -> None:
    report = factory.report(
        headline="TLS 1.0 연결이 거부됩니다",
        body=BODY.replace("### 연결 거부 시점", "### 연결이 끊깁니다"),
        impact_groups=[factory.group([factory.resource("stlegacy")], label="TLS 1.0을 씁니다")],
    )
    [action] = report.actions
    report.actions = [action.model_copy(update={"task": "TLS 버전을 올립니다."})]
    told = "\n".join(find_issues(report, SOURCES))
    assert '"TLS 1.0 연결이 거부됩니다", "연결이 끊깁니다", "TLS 버전을 올립니다."' in told

    published, _ = finalize(report, SOURCES, "{values}")
    assert published.headline == "TLS 1.0 연결이 거부됨"
    assert published.body.startswith("### 연결이 끊김\n\n")
    assert published.actions[0].task == "TLS 버전을 올림"
    assert published.impact_groups[0].label == "TLS 1.0을 씀"


@pytest.mark.parametrize(
    "language, topic, fact",
    [
        ("ko", "지원 대상과 보안 경계", "Key Vault와 Event Hubs만 지원"),
        ("ko", "호스팅 조건 확인", "v2와 IPv4 백엔드가 적용 조건"),
        ("ko", "계정 유형과 네트워크 규칙을 먼저 확인", "공개 네트워크를 끈 계정은 대상에서 제외"),
        ("ko", "이전 전에 코드와 플랜을 확인합니다", "Linux Consumption은 플랜부터 이전"),
        ("en", "Scope and conditions", "Only for TLS 1.3 clients"),
        ("ja", "適用範囲と条件", "TLS 1.3 のクライアントだけが対象"),
    ],
)
def test_a_heading_has_to_say_more_than_its_topic(language, topic, fact) -> None:
    assert f'"{topic}"' in heading_issues(f"### {topic}\n\nText.", language)[0]
    assert heading_issues(f"### {fact}\n\nText.", language) == []


def test_what_a_rewrite_did_not_fix_is_removed_or_disclosed(factory) -> None:
    broken = factory.report(
        effective_date="2031-05-01",
        summary="요금이 37% 오릅니다.",
        actions=[
            ActionItem(
                task="올립니다.", deadline="2030-01-01", targets=["G1", "G9"], command="rm x"
            )
        ],
    )
    report, changes = finalize(broken, SOURCES, "확인하지 못한 값: {values}")

    assert report.effective_date == ""
    action = report.actions[0]
    assert (action.deadline, action.targets, action.command) == ("", ["G1"], "")
    assert action.command_withheld
    assert report.open_questions == ["확인하지 못한 값: 37%"]
    assert len(changes) == 3


def test_form_is_settled_without_asking_the_writer_again(factory) -> None:
    group = factory.group([factory.resource("psql-order", "shop-prod")])
    report = factory.report(
        body="### 제목\n디스크만 복제했고, VM은 켜지 않았습니다([복제 범위](https://learn.microsoft.com/a)). "
        "기존보다 [낮은 요금](https://learn.microsoft.com/b)이 적용됩니다.\n그대로 쓰지 마세요:\n"
        "- 운영\n- 결제",
        environment="psql-order (shop-prod)은 공개되어 있습니다. 확장은 4월에 퇴역됩니다.",
        impact_groups=[group],
    )
    tidy, _ = finalize(report, report.model_dump_json(), "{values}")
    assert tidy.body == (
        "### 제목\n\n디스크만 복제했고, [VM은 켜지 않았습니다](https://learn.microsoft.com/a). "
        "기존보다 [낮은 요금](https://learn.microsoft.com/b)이 적용됩니다.\n\n"
        "그대로 쓰지 마십시오:\n- 운영\n- 결제"
    )
    assert tidy.environment.startswith("shop-prod / psql-order은")
    assert tidy.environment.endswith("확장은 4월에 지원이 종료됩니다.")


@pytest.mark.parametrize(
    ("text", "tidy"),
    [
        (  # the name of a source behind the last sentence, also more than one
            "배포 준비도 끝내야 합니다. [설정 절차](u1) [지원 리전](u2)",
            "[배포 준비도 끝내야 합니다](u1).",
        ),
        (  # a sentence that only says where to look
            "앱은 계속 실행됩니다. [달라지는 점](u1)을 확인할 수 있습니다. 다음은 시험입니다.",
            "[앱은 계속 실행됩니다](u1). 다음은 시험입니다.",
        ),
        (
            "정책도 [설정해야 합니다](u1). 자세한 [절차](u2)를 참고하십시오.",
            "정책도 [설정해야 합니다](u1).",
        ),
        ("정책을 켭니다. [Java 25는 2029년까지 지원됩니다](u1).", None),
        ("정책을 켭니다. [Java 25](u1)는 2029년까지 지원됩니다.", None),
        ("[지원 리전](u1)을 확인하십시오.", None),
    ],
)
def test_a_source_is_linked_from_the_words_it_proves(text, tidy) -> None:
    assert tidy_text(text, "ko") == (tidy or text)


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


def test_the_writer_gets_totals_that_count_shared_subscriptions_once(factory) -> None:
    java11 = factory.group([factory.resource("a", "prod"), factory.resource("b", "dev")])
    java17 = factory.group([factory.resource("c", "prod"), factory.resource("d", "test")], "G2")

    assert "All groups together: 4 resource(s) in 3 subscription(s)" in describe_groups(
        [java11, java17]
    )
    assert "together" not in describe_groups([java11])


SCENE = {
    "kind": "swap",
    "stays": "연결 규칙",
    "incoming": {"name": "TLS 1.2", "note": "새 기본값", "object": "lock", "state": "new"},
    "outgoing": {"name": "TLS 1.0", "object": "lock"},
    "by": "Storage가 거부",
}
LABELS = [
    "TLS 1.0 allowed: connections fail from 1 February 2027",
    "Storage asks for TLS 1.2",
    "Old clients fail",
    "Connection rule",
    "TLS 1.2",
    "new default",
    "TLS 1.0",
    "refused by Storage",
]


def _translation(report, **changes) -> dict:
    """Answer of the writer to the translation request of a report with one scene."""
    prompt = translation_request(report, "en")
    article = prompt.split("## Article\n", 1)[1].split("\n\n## Labels", 1)[0]
    data = json.loads(article)
    data.update(
        headline="End of TLS 1.0 in Storage.",
        body="### Title\n\nText\n\n[[F1]]",
        open_questions=[f"[{number}] {label}." for number, label in enumerate(LABELS, start=1)],
    )
    data["actions"][0].update(task="Raise the minimum TLS version.", deadline="1999-01-01")
    return {**data, **changes}


def _illustrated(factory):
    figure = Figure(id="F1", kind="scene", title="TLS 1.2 필수", caption="주의", scene=SCENE)
    return factory.report(body="### 제목\n\n본문\n\n[[F1]]", figures=[figure])


def test_translation_carries_over_every_word_and_no_fact(factory) -> None:
    report = _illustrated(factory)
    prompt = translation_request(report, "en")
    assert "[4] 연결 규칙\n[5] TLS 1.2\n[6] 새 기본값" in prompt

    data = _translation(report)
    translated = apply_translation(report, Draft.model_validate(data), "en")

    assert translated.language == "en"
    assert translated.headline == "End of TLS 1.0 in Storage"
    assert translated.impact_groups[0].label == LABELS[0]
    assert translated.impact_groups[0].resources == report.impact_groups[0].resources
    assert translated.actions[0].task == "Raise the minimum TLS version"
    assert translated.actions[0].deadline == "2027-02-01"
    figure = translated.figures[0]
    assert [figure.title, figure.caption] == LABELS[1:3]
    assert figure.scene.incoming.name == "TLS 1.2" and figure.scene.incoming.state == "new"
    assert figure.scene.by == "refused by Storage"
    assert translation_problems(report, json.dumps(data), "en") == ""


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"open_questions": [f"[{n}] x" for n in range(1, 8)]}, r"lacks the labels \[8\]"),
        ({"actions": []}, "exactly the entries of the original"),
        ({"body": "The figure is gone"}, r"needs the lines \[\[F1\]\]"),
    ],
)
def test_a_translation_with_another_structure_is_returned(factory, changes, problem) -> None:
    report = _illustrated(factory)
    data = _translation(report, **changes)
    with pytest.raises(ValueError, match=problem):
        apply_translation(report, Draft.model_validate(data), "en")
    assert "solved" in translation_problems(report, json.dumps(data), "en")


@pytest.mark.parametrize(
    "body",
    [
        "### Title\nText\n- one\n- two\n\n[[F2]]",
        "### Title\n\nText [[F1]]\n\n- one\n- two\n\n[[F2]]",
        "### Title\n\nText [[F1]]\n\n[[F1]]\n\n- one\n- two\n\n[[F2]]",
        "### Title\n\nText\n\n[[F2]]\n\n- one\n- two\n\n[[F1]]",
    ],
)
def test_a_figure_line_that_a_translation_forgot_or_moved_is_put_back(factory, body) -> None:
    report = _illustrated(factory).model_copy(
        update={"body": "### 제목\n\n본문\n\n[[F1]]\n\n- 하나\n- 둘\n\n[[F2]]"}
    )
    data = _translation(report, body=body)
    translated = apply_translation(report, Draft.model_validate(data), "en")
    assert translated.body == "### Title\n\nText\n\n[[F1]]\n- one\n- two\n\n[[F2]]"


def test_a_translated_title_is_not_a_sentence_either(factory) -> None:
    report = _illustrated(factory)
    data = _translation(report, headline="Storage の TLS 1.0 接続が終了します")
    assert "接続が終了します" in translation_problems(report, json.dumps(data), "ja")


def test_a_translated_label_has_to_fit_into_the_picture(factory) -> None:
    report = _illustrated(factory)
    data = _translation(report)
    data["open_questions"][3] = "[4] The rule that decides which connections Storage still accepts"
    assert "is too long for its place" in translation_problems(report, json.dumps(data), "en")
