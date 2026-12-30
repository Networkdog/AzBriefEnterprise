"""Pictures of an article: what the illustrator gets, what is checked, and where they go."""

import json
from typing import Any

import pytest

from src.agent.documents import Document, DocumentLibrary, Visual
from src.agent.illustrating import IllustrationDesk, Illustrations

LEARN = "https://learn.microsoft.com/en-us/azure"
PAGE = (
    "# Contoso Gateway\n\nSupport for **Contoso Gateway v1** ends on [February 1, 2027](/end). "
    "Gateways continue to run without security updates. Move to Contoso Gateway v2, which is "
    "supported until May 2029.\n\n| Tier | Storage |\n| --- | --- |\n| v1 | 32 TiB |\n"
    "| v2 | 64 TiB |\n\nYou can create up to four replicas."
)
BODY = (
    "### 지원 종료\n\n[v1 지원](https://learn.microsoft.com/a)이 끝납니다.\n\n"
    "### 옮기는 방법\n\nv2로 옮깁니다."
)
END = {
    "kind": "end",
    "ending": "Contoso Gateway v1",
    "end_date": "2027-02-01",
    "afterwards": "runs_unsupported",
    "consequence": "보안 업데이트 없음",
    "successor": "Contoso Gateway v2",
    "successor_until": "2029-05",
    "move": "v2로 전환",
    "limit": "",
}
TABLE = {"kind": "comparison", "columns": ["버전", "저장소"], "rows": [["v1", "32 TiB"]] * 2}


def _picture(content: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "statement": "v1 지원이 끝납니다.",
        "evidence": ["Support for Contoso Gateway v1 ends on February 1, 2027."],
        "misreading": "",
        "content": content,
        "paragraph": "P1",
        "title": "v1 지원 종료",
        "caption": "그 전에 v2로 옮깁니다.",
        **changes,
    }


def _answer(*pictures: dict[str, Any]) -> Illustrations:
    return Illustrations.model_validate_json(json.dumps({"figures": pictures}))


@pytest.fixture
def desk(fakes, factory) -> IllustrationDesk:
    """An article of two paragraphs over one page with one official diagram."""
    library = DocumentLibrary(fakes.Learn({}))
    page = Document("D1", f"{LEARN}/gateway", "Contoso Gateway", 0, content=PAGE, visuals=["V1"])
    library.documents["D1"] = page
    library.visuals["V1"] = Visual(
        "V1", f"{LEARN}/media/gateway.png", "Traffic through the gateway", "", "Overview", "D1"
    )
    return IllustrationDesk(
        factory.report(body=BODY),
        announcement="Title: Retirement: Contoso Gateway v1",
        library=library,
        documents=[page],
        material=PAGE,
    )


def test_the_illustrator_gets_numbered_paragraphs_images_and_label_rules(desk) -> None:
    article = desk.request().split("## Article\n", 1)[1]
    assert "### 지원 종료\n\n[P1] v1 지원이 끝납니다.\n\n### 옮기는 방법\n\n[P2]" in article
    assert "https://" not in article
    assert "[V1] in D1, section 'Overview': Traffic through the gateway" in desk.request()
    assert "라벨은 짧은 명사구입니다" in desk.request()


def test_a_sound_picture_goes_below_the_paragraph_it_explains(desk) -> None:
    diagram = _picture({"kind": "image", "image": "[V1]"}, paragraph="P2", title="구조.")
    answer = _answer(diagram, _picture(END))
    assert desk.find_problems(answer) == []

    report, dropped = desk.illustrate(answer, {})
    assert dropped == []
    assert "끝납니다.\n\n[[F1]]\n\n### 옮기는 방법\n\nv2로 옮깁니다.\n\n[[F2]]" in report.body
    first, second = report.figures
    assert first.scene.successor == "Contoso Gateway v2"
    assert (second.title, second.image_url) == ("구조", f"{LEARN}/media/gateway.png")
    assert (second.source_title, second.source_url) == ("Contoso Gateway", f"{LEARN}/gateway")


@pytest.mark.parametrize(
    ("picture", "problem"),
    [
        (_picture(END, evidence=["Support ended last year."]), "is not in the material"),
        (
            _picture(END, evidence=["Support for Contoso Gateway v2 ends on March 1, 2030."]),
            "is not in the material",
        ),
        (_picture(END, evidence=[]), "evidence is empty"),
        (
            _picture(END, evidence=["| Tier | Storage |\n| v2 | 128 TiB |"]),
            "is not in the material",
        ),
        (_picture(END, title="2028년 3월 종료"), "2028-03"),
        (_picture({**END, "end_date": "2027-03-01"}), "2027-03-01 does not appear"),
        (_picture({**END, "end_date": "soon"}), "is not a date"),
        (_picture({**END, "limit": "리전당 최대 128개"}), "'128' is neither"),
        (_picture({**END, "successor": "Contoso Gateway v3"}), "'v3' is neither"),
        (_picture({**END, "consequence": "보안 업데이트 " * 8}), "too long for its place"),
        (_picture({**END, "consequence": "更新なし 変更"}), "font has no"),
        (_picture({"kind": "image", "image": "V7"}), "not in the list of official images"),
        (_picture(TABLE), "only accompanies a scene"),
    ],
)
def test_a_picture_the_sources_or_the_space_do_not_support_is_returned(
    desk, picture, problem
) -> None:
    problems = desk.find_problems(_answer(picture))
    assert problem in " ".join(problems)
    assert problem in desk.correction(problems)


@pytest.mark.parametrize(
    "quote",
    [
        "Support for Contoso Gateway v1 ends on February 1, 2027.",  # without its formatting
        "Gateways continue to run ... supported until May 2029",
        "| Tier | Storage |\n| --- | --- |\n| v2 | 64 TiB |",  # without the row between
        # Without a word, and two sentences joined that do not follow each other.
        "Support for Contoso Gateway v1 ends on February 1, 2027. Move to v2, which is supported "
        "until May 2029.",
    ],
)
def test_a_passage_is_found_however_it_was_copied(desk, quote) -> None:
    assert desk.find_problems(_answer(_picture(END, evidence=[quote]))) == []


def test_quantities_count_as_supported_in_digits_and_in_words(desk) -> None:
    def growth(before: float, after: float, unit: str) -> Illustrations:
        amounts = [
            {"name": "v1", "note": "", "value": before, "state": "existing"},
            {"name": "v2", "note": "", "value": after, "state": "new"},
        ]
        return _answer(_picture({"kind": "growth", "unit": unit, "amounts": amounts}))

    assert desk.find_problems(growth(32, 64, "TiB")) == []
    assert "the value 128 does not appear" in " ".join(desk.find_problems(growth(32, 128, "TiB")))
    assert desk.find_problems(growth(2, 4, "개"))[0].endswith(
        "value 2 does not appear in the sources."
    )


def test_a_table_says_nothing_about_what_the_sources_leave_open(desk) -> None:
    unknown = {**TABLE, "rows": [["v1", "32 TiB"], ["v2", "자료에 미기재"]]}
    problems = desk.find_problems(_answer(_picture(END), _picture(unknown)))
    assert problems == [
        "Picture 2 (comparison): a cell does not say anything; leave out the row or choose "
        "another form."
    ]


def test_pictures_do_not_repeat_each_other_and_stay_few(desk) -> None:
    problems = desk.find_problems(_answer(_picture(END), _picture(END)))
    assert "another picture already has this form" in problems[0]
    report, dropped = desk.illustrate(_answer(_picture(END), _picture(END)), {})
    assert len(report.figures) == len(dropped) == 1


def test_the_reviewer_sees_what_a_picture_says_and_misreadings_do_not_cost_it(desk) -> None:
    answer = _answer(_picture(END), _picture({"kind": "image", "image": "V1"}))
    request = desk.fact_check_request(answer)
    assert "JSON" in request and PAGE[:40] in request
    assert "- Contoso Gateway v1: 2027년 2월 1일 지원 종료" in request
    assert "### Picture 2" not in request  # an official image is not a statement of ours

    verdict = {
        "errors": [
            {"picture": 1, "error": "v2 is supported longer.", "source": "May 2029", "false": True},
            {"picture": "F1", "error": "Looks like an outage.", "false": False},
            {"picture": 9, "error": "no such picture"},
            "malformed",
        ]
    }
    every = desk.misstatements(answer, verdict, only_false=False)
    assert every == {1: "v2 is supported longer. Source: May 2029 Looks like an outage."}
    false = desk.misstatements(answer, verdict, only_false=True)
    assert false == {1: "v2 is supported longer. Source: May 2029"}

    report, dropped = desk.illustrate(answer, false)
    assert [figure.kind for figure in report.figures] == ["image"]
    assert "supported longer" in dropped[0]


def test_a_title_written_as_a_sentence_does_not_cost_the_picture(desk) -> None:
    answer = _answer(_picture(END, title="v1 지원이 끝납니다"))
    assert "ends with a noun" in desk.find_problems(answer)[0]
    report, dropped = desk.illustrate(answer, {})
    assert report.figures[0].title == "v1 지원이 끝남" and dropped == []


def test_an_inaccurate_quotation_does_not_cost_a_picture_that_is_right(desk) -> None:
    answer = _answer(_picture(END, evidence=["v1 is over in February."]))
    assert "is not in the material" in desk.find_problems(answer)[0]
    report, dropped = desk.illustrate(answer, {})
    assert len(report.figures) == 1 and dropped == []
