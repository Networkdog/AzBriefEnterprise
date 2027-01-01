"""The language of a finished report: what the editor is asked, scored, and allowed to change."""

import json

import pytest

from src.agent.editing import CopyDesk
from src.agent.instructions import language_rules
from src.agent.models import Figure, Reference
from src.illustration.models import FitScene

URL = "https://learn.microsoft.com/azure/redis/retirement"
BODY = (
    "### 기존 게이트웨이 전환 미지원\n\n"
    f"Redis 6은 2027년 3월에 [지원이 끝납니다]({URL}). 이 경험은 `redis-cli`에서 바꿀 수 없습니다.\n\n"
    "[[F1]]\n\n"
    "| 버전 | 지원 |\n|---|---|\n\n"
    "새 캐시는 Redis 7을 씁니다."
)


@pytest.fixture
def report(factory):
    """Article with a picture, a table, a link, and code."""
    picture = Figure(
        id="F1",
        kind="comparison",
        title="버전별 지원",
        caption="대상은 Redis 6입니다.",
        columns=["버전", "지원"],
        rows=[["Redis 6", "지원 종료"], ["Redis 7", "지원 종료 아님"], ["Redis 5", "지원 종료"]],
    )
    return factory.report(
        body=BODY, figures=[picture], references=[Reference(title="Redis", url=URL, note="일정")]
    )


def _answer(desk: CopyDesk, rewrites: dict[str, str], severity: str = "minor") -> str:
    """Answer that rewrites the sentences that begin as given and passes all others."""
    lines = desk.request().split("## Article\n")[1].splitlines()
    numbered = [line[1:].split("] ", 1) for line in lines if line.startswith("[")]
    sentences = []
    for number, text in numbered:
        new = next(
            (new for old, new in rewrites.items() if text.removeprefix("### ").startswith(old)), ""
        )
        sentences.append(
            {
                "n": int(number),
                "severity": severity if new else "none",
                "category": "wording" if new else "",
                "problem": "",
                "rewrite": new,
            }
        )
    return json.dumps({"sentences": sentences}, ensure_ascii=False)


def test_the_editor_sees_every_sentence_once_and_nothing_that_is_no_prose(report) -> None:
    article = CopyDesk(report).request().split("## Article\n")[1]

    assert "] ### 기존 게이트웨이 전환 미지원\n" in article
    assert "] Redis 6은 2027년 3월에 [지원이 끝납니다](L1).\n[" in article
    assert "https://" not in article and "[[F1]]" not in article and "|" not in article
    # A label that is only a name has no language, and a repeated one is asked for once.
    assert "] Redis 7\n" not in article and article.count("] 지원 종료\n") == 1


def test_rewrites_land_in_their_place_and_links_keep_their_address(report) -> None:
    desk = CopyDesk(report)
    edited, review = desk.edit(
        _answer(
            desk,
            {
                "기존 게이트웨이": "### 기존 게이트웨이는 전환 불가, 새로 배포 필요",
                "Redis 6은": "Redis 6은 2027년 3월부터 [지원하지 않습니다](L1).",
                "이 경험은": "body: 이 설정은 `redis-cli`에서 바꿀 수 없습니다.",
                "대상은": "Redis 6만 지원이 끝납니다.",
                "지원 종료": "지원 중단",
            },
        )
    )

    changed = BODY.replace("전환 미지원", "는 전환 불가, 새로 배포 필요").replace(
        "게이트웨이 는", "게이트웨이는"
    )
    changed = changed.replace("이 경험은", "이 설정은")
    # Where an affirmation became a negation, or the other way round, the original stays.
    assert edited.body == changed
    assert review.refused == {"negation": 2} and review.rewritten == 4
    figure = edited.figures[0]
    assert figure.caption == "Redis 6만 지원이 끝납니다."
    assert [row[1] for row in figure.rows] == ["지원 중단", "지원 종료 아님", "지원 중단"]
    assert edited.model_copy(update={"body": BODY, "figures": report.figures}) == report


@pytest.mark.parametrize(
    ("rewrite", "reason"),
    [
        ("Redis 6은 2027년 4월에 [지원이 끝납니다](L1).", "number"),
        ("Redis 6은 2027년 3월에 [지원이 끝납니다](L2).", "link"),
        ("Redis 6은 2027년 3월에 [지원이 끝납니다](L1). HorizonDB는 계속 지원합니다.", "name"),
        ("Redis 6은 2027년 3월에 `EOL`로 [지원이 끝납니다](L1).", "code"),
        ("Redis 6은 2027년 3월에 [끝나지 않습니다](L1).", "negation"),
        ("Redis 6은 2027년 3월에 " + "아주 오랫동안 " * 12 + "[지원이 끝납니다](L1).", "length"),
        ("Redis 6은 2027년 3월에 [지원이 끝난다는 점입니다](L1).", "phrase"),
        ("Redis 6은 2027년 3월에 [지원이 끝납니다](L1).", "same"),
        ("Redis 6은 2027년 세 번째 달에 [지원이 끝납니다](L1).", ""),
    ],
)
def test_a_rewrite_that_says_something_else_is_not_taken_over(report, rewrite, reason) -> None:
    desk = CopyDesk(report)
    edited, review = desk.edit(_answer(desk, {"Redis 6은": rewrite}))
    assert review.refused == ({reason: 1} if reason else {}) and (edited == report) == bool(reason)


@pytest.mark.parametrize(
    ("sentence", "rewrite", "taken"),
    [
        ("공용 액세스가 꺼져 있습니다.", "공용 액세스가 비활성화되어 있습니다.", True),
        ("공용 액세스가 꺼져 있습니다.", "공용 액세스가 활성화되어 있지 않습니다.", True),
        ("검색이 바로 켜지는 것은 아닙니다.", "검색이 바로 활성화되지는 않습니다.", True),
        ("VM을 끄면 접속할 수 없습니다.", "VM을 중지하면 접속할 수 없습니다.", True),
        ("한 번 켜면 해제할 수 없습니다.", "한 번 활성화하면 비활성화할 수 없습니다.", True),
        ("공용 액세스가 꺼져 있습니다.", "공용 액세스가 활성화되어 있습니다.", False),
        ("기능이 꺼져 있어 쓸 수 없습니다.", "기능이 활성화되어 있어 쓸 수 없습니다.", False),
        ("VM을 끄면 요금이 줄어듭니다.", "VM을 시작하면 요금이 줄어듭니다.", False),
    ],
)
def test_a_rewrite_does_not_switch_on_what_is_off(factory, sentence, rewrite, taken) -> None:
    desk = CopyDesk(factory.report(environment=sentence))
    edited, review = desk.edit(_answer(desk, {sentence: rewrite}))
    assert edited.environment == (rewrite if taken else sentence)
    assert review.refused == ({} if taken else {"negation": 1})


def test_code_points_out_spoken_words_that_an_editor_may_pass_over(factory) -> None:
    request = CopyDesk(
        factory.report(environment="로그를 꺼내 확인합니다. 이 기능은 끌 수 없습니다.")
    ).request()
    [found] = [line for line in request.split("## Article")[0].splitlines() if '"끌"' in line]
    assert f"{found.split(']')[0]}] 이 기능은 끌 수 없습니다." in request

    written = factory.report(environment="이 기능은 비활성화할 수 없습니다.")
    assert "## Found by a program" not in CopyDesk(written).request()


def test_the_examples_of_good_prose_need_no_correction_themselves(factory) -> None:
    examples = language_rules("ko").split("본보기 1", 1)[1]
    request = CopyDesk(factory.report(body=examples)).request()
    assert "artifact streaming" in request and "## Found by a program" not in request


def test_a_link_that_the_editor_forgot_is_put_back(report) -> None:
    desk = CopyDesk(report)
    rewrite = (
        "Redis 6을 쓰는 캐시는 2027년 3월이 지나면 지원이 끝납니다. 그 뒤에는 패치도 끊깁니다."
    )
    edited, review = desk.edit(_answer(desk, {"Redis 6은": rewrite}))
    assert review.refused == {} and f" [지나면 지원이 끝납니다]({URL}). 그 뒤에는" in edited.body


def test_the_score_falls_with_the_weight_and_the_density_of_findings(factory) -> None:
    short = CopyDesk(factory.report(body="### 제목\n\n" + "문장입니다. " * 50))
    long = CopyDesk(factory.report(body="### 제목\n\n" + "문장입니다. " * 200))
    weak = {"2027년": "2027년 3월에 지원이 끝납니다."}

    assert short.read(_answer(short, {})).score == 100
    minor, major = (short.read(_answer(short, weak, kind)) for kind in ("minor", "major"))
    assert (minor.minor, major.major) == (1, 1) and major.score < minor.score < 100
    assert long.read(_answer(long, weak)).score > minor.score

    with pytest.raises(ValueError, match="requested form"):
        short.read("I like it.")


def test_labels_that_do_not_fit_into_the_picture_stay_as_they_were(factory) -> None:
    scene = FitScene(
        kind="fit",
        platform="게이트웨이",
        parts=[
            {"name": "미소비 WAL", "object": "app", "state": "existing"},
            {"name": "새 경로", "object": "app", "state": "new"},
        ],
    )
    figure = Figure(id="F1", kind="scene", title="게이트웨이 경로 추가 지원", scene=scene)
    desk = CopyDesk(factory.report(body="### 제목\n\n문장입니다.\n\n[[F1]]", figures=[figure]))
    edited, _ = desk.edit(
        _answer(
            desk,
            {
                "게이트웨이 경로": "게이트웨이에 경로 추가",
                "미소비 WAL": "아직 아무도 읽지 않아 쌓인 WAL 기록",
            },
        )
    )
    after = edited.figures[0]
    assert after.title == "게이트웨이에 경로 추가"
    assert "미소비 WAL" in after.texts


def test_english_sentences_are_split_at_their_full_stop(factory) -> None:
    desk = CopyDesk(
        factory.report(
            language="en", body="### End of Redis 6\n\nIt ends on v7.2, e.g. in March. Use Redis 7."
        )
    )
    article = desk.request().split("## Article\n")[1]
    assert "] It ends on v7.2, e.g. in March.\n[" in article and "] Use Redis 7.\n" in article

    edited, review = desk.edit(_answer(desk, {"End of Redis 6": "Support for Redis 6 ends"}))
    assert review.refused == {"phrase": 1} and edited.body.startswith("### End of Redis 6")
