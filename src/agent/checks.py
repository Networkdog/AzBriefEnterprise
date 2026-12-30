"""Deterministic checks of a finished draft against its sources.

Problems are phrased as corrections for the writer. Whatever survives the single rewrite is
removed or disclosed by :func:`finalize`, never delivered silently.
"""

from __future__ import annotations

import re
from typing import Iterable

from src.agent.models import ActionItem, RelevanceStatus, UpdateReport

_MONTHS = (
    "january february march april may june july august september october november december".split()
)
_MONTH = "|".join(f"{name[:3]}(?:{name[3:]})?" for name in _MONTHS)
_DATE_PATTERNS = (
    re.compile(r"(?<!\d)(?P<y>20\d\d)[-./](?P<m>\d{1,2})(?:[-./](?P<d>\d{1,2}))?(?!\d)"),
    re.compile(r"(?P<y>20\d\d)\s*[년年]\s*(?P<m>\d{1,2})\s*[월月](?:\s*(?P<d>\d{1,2})\s*[일日])?"),
    re.compile(
        rf"\b(?P<mn>{_MONTH})\.?\s+(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+)?(?P<y>20\d\d)", re.I
    ),
    re.compile(
        rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<mn>{_MONTH})\.?,?\s+(?P<y>20\d\d)", re.I
    ),
)
_QUANTITY = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s?"
    r"(%|퍼센트|TiB|GiB|MiB|KiB|TB|GB|MB|KB|Gbps|Mbps|IOPS|ms|vCPU|USD|달러)"
)
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.-])\d+(?:,\d{3})*(?:\.\d+)*(?![A-Za-z0-9_])")
_NUMBER_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)*")
# Written like a name, but general vocabulary that a source may spell out.
_GENERAL_NAMES = frozenset("vnet vnets iaas paas saas ipv4 ipv6 vms apis urls ids".split())
_LENGTHS = {
    # (본문 최소, 본문 최대, 환경 최대): 한국어·일본어는 글자, 그 밖의 언어는 단어 기준
    "ko": (350, 1_000, 420),
    "ja": (350, 1_000, 420),
    "": (150, 430, 160),
}
MAX_READING_TIME = 2.4  # minutes; readers were promised one to two
_PROCESS_WORDS = re.compile(
    r"Resource Graph|\bKQL\b|쿼리 결과|조회 결과|조사 결과에|제공된 (?:문서|자료)|query result|"
    r"supplied document|クエリ結果",
    re.IGNORECASE,
)
MAX_CHECKED_NAMES = 300
# 한국어 조사가 이름 바로 뒤에 붙으므로 경계는 ASCII 문자로만 판단한다.
_BEFORE, _AFTER = r"(?<![A-Za-z0-9_./-])", r"(?![A-Za-z0-9_/-])"
_LEAKED_ID = re.compile(rf"{_BEFORE}(?:[DVQ]\d{{1,3}}|G[1-6]){_AFTER}")
_KOREAN_PHRASES = (
    (
        re.compile(r"(?m)^이번 (?:업데이트|발표|공지|변경|GA|preview)"),
        "공지가 아니라 바뀐 대상이나 시점으로 문장을 시작합니다",
    ),
    (
        re.compile(
            r"[가-힣]+(?:다는|하는|되는|이라는|인|한|던) (?:점|방식|의미|구조|성격|형태|셈|측면)입니다"
        ),
        "의존명사 대신 동사로 문장을 끝냅니다",
    ),
    (
        re.compile(r"수 있게 (?:합니다|해 줍니다|해줍니다|만듭니다|됩니다)"),
        "사람이나 조건을 주어로 '~할 수 있습니다'라고 씁니다",
    ),
    (re.compile(r"하는 것을 (?:권장|추천|고려)"), "'~하는 편이 좋습니다'처럼 씁니다"),
    (
        re.compile(
            r"(?:일반 공급|General Availability|GA)[^.\n]{0,20}(?:상태로|되었습니다|됐습니다)"
        ),
        "'정식 출시되었습니다/정식으로 지원합니다'로 씁니다",
    ),
    (
        # "동작을 확인합니다" 같은 작업 단계는 그대로 두고, 문서를 보라는 말만 찾는다.
        re.compile(
            r"\[(?:[^\]]*(?:문서|가이드|안내|페이지|링크)[^\]]*확인|"
            r"[^\]]*(?:방법|방식|절차|범위|예외|목록|조건|제한|차이)[을를] 확인|[^\]]*참[고조])"
            r"(?:합니다|하세요|하십시오|할 수 있습니다)\](?=\()"
        ),
        "문장 안의 말을 링크로 만들고, 문서를 보라는 문장을 따로 붙이지 않습니다",
    ),
    (re.compile(r"(?:검토|확인)(?:이|가) 필요합니다"), "무엇을 어디에서 확인하는지 직접 씁니다"),
)

# "…하지 않습니다([출처 이름](url))." → "…[하지 않습니다](url)."
_LINK_AFTER_SENTENCE = re.compile(
    r"(?<!\S)((?:[^\s.,\[\]()]+ ){0,4}[^\s.,\[\]()]*(?:니다|시오)) ?\(?\[[^\]\n]+\]\(([^)\s]+)\)\)?\.?"
)
_CASUAL_REQUEST = re.compile(r"(?<=[가-힣])세요(?![가-힣])")
# Literal translations of "retire".
_RETIRED = (
    (re.compile(r"(?:퇴역|은퇴)(?=[되된될됩됐])"), "지원이 종료"),
    (re.compile(r"퇴역|은퇴(?!자)"), "지원 종료"),
)
# What gives away a sentence that stands where a title belongs.
_SENTENCE = {
    "ko": re.compile(
        r"(?:니다|니까|세요|십시오|[어아해돼네까나지]요|죠|[는았었였겠있없않이하되]다)$"
    ),
    "ja": re.compile(r"(?:です|ます|ません|ました|でした|ください|ましょう)$"),
    # A verb behind its subject. The task of an action begins with the verb.
    "en": re.compile(
        r"(?<!^)(?<!\bto )(?<!\bthat )(?<!\bwhich )(?<!\bfront )(?<!\bback )\b(?:is|are|was|were|"
        r"will|can|has|have|gets?|adds|ends|supports|requires?|needs|stays?|covers|applies|"
        r"becomes?|brings|lets|allows|enables|loses|determines?|protects?|depends|works|keeps?|"
        r"remains?|continues?)\b",
        re.IGNORECASE,
    ),
}
_HEADING_LINE = re.compile(r"(?m)^(#+ )(.+?)[ \t]*$")
# A heading that names a topic and keeps back what the paragraphs below say about it.
_TOPIC_ONLY = {
    "ko": re.compile(
        r"(?:조건|범위|대상|경계|사항|방법|절차|개요|배경|제약|특징|영향|차이|판단|한계)$"
    ),
    "ja": re.compile(
        r"(?:条件|範囲|対象|概要|方法|手順|背景|注意点|制約|要件|影響|違い)(?:の?(?:確認|検討|整理))?$"
    ),
    "": re.compile(
        r"^(?:[\w-]+ ){0,3}(?:overview|scope|conditions|requirements|prerequisites|limitations|"
        r"background|considerations|details)$",
        re.IGNORECASE,
    ),
}
_SAYS_SOMETHING = re.compile(r"[은는이가] |[はが]")
# One that only sends the reader off to check something, also when it is still a sentence.
_CHORE = re.compile(
    r" (?:(?:확인|검토|고려|반영|점검|이해)(?:합니다|하세요|하십시오|하기)?|봅니다|살핍니다|살펴봅니다)$"
)
_REQUEST_END = re.compile(r"(?:하(?:세요|십시오)|으?(?:세요|십시오))$")
_FIRST_SYLLABLE, _SYLLABLES, _FINALS = ord("가"), 11_172, 28
_FINAL_N, _FINAL_M, _FINAL_B = 4, 16, 17  # positions of ㄴ, ㅁ, and ㅂ among the final consonants
# Stems on ㄹ lose it before "-ㅂ니다" and "-ㄴ다" and keep it in the noun: 만듭니다, 만듦.
_KEEPS_L = {"드": "듦", "여": "엶", "푸": "풂"}
_REGULAR_B = frozenset("잡입뽑좁접집꼽씹업")  # 잡습니다, 잡음; all others as in 쉽습니다, 쉬움
# Indented lines, list items, table rows, quotations, and code follow each other directly.
_BOUND_LINE = re.compile(r"\s|[-*+] |\d+[.)] |[|>]|```")

_DESTRUCTIVE = re.compile(
    r"(?<![\w-])(delete|purge|remove|destroy|rm|drop|truncate|reset|failover|stop|restart|"
    r"deallocate|detach|disable|format)(?![\w-])|Remove-Az|Stop-Az|Restart-Az|--force|--yes|(?<!\S)-y(?!\S)",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"<[^<>\n]+>|\{\{?[^{}\n]+\}?\}|\byour[-_ ]\w+|\bmy[A-Z_-]\w+|\.\.\.")


def dates_in(text: str) -> set[tuple[int, int, int]]:
    """Dates mentioned in a text as (year, month, day); day 0 stands for a whole month."""
    found: set[tuple[int, int, int]] = set()
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            groups = match.groupdict()
            if groups.get("mn"):
                month = [name[:3] for name in _MONTHS].index(groups["mn"][:3].lower()) + 1
            else:
                month = int(groups["m"])
            if 1 <= month <= 12:
                found.add((int(groups["y"]), month, int(groups["d"] or 0)))
    return found


def _ungrounded_dates(text: str, known: set[tuple[int, int, int]]) -> list[str]:
    months = {(year, month) for year, month, _ in known}
    missing = []
    for year, month, day in sorted(dates_in(text)):
        grounded = (year, month, day) in known if day else (year, month) in months
        if not grounded:
            missing.append(f"{year}-{month:02d}" + (f"-{day:02d}" if day else ""))
    return missing


def _mentioned(number: str, digits: str) -> bool:
    """Whether a number stands in sources from which the separators were removed."""
    number = re.escape(number.replace(",", ""))
    return re.search(rf"(?<![A-Za-z\d.]){number}(?!\d|\.\d)", digits) is not None


def _ungrounded_quantities(text: str, sources: str) -> list[str]:
    digits = sources.replace(",", "")
    missing = [match[0] for match in _QUANTITY.finditer(text) if not _mentioned(match[1], digits)]
    return list(dict.fromkeys(missing))


def missing_numbers(text: str, sources: str, *, smallest: int = 10) -> list[str]:
    """Numbers in a picture that the sources mention neither in digits nor as a word.

    Smaller whole numbers than ``smallest`` pass, because labels count with them: zone 1, zone 2.
    """
    for pattern in _DATE_PATTERNS:
        text = pattern.sub(" ", text)
    digits = sources.replace(",", "")
    missing = []
    for number in dict.fromkeys(_NUMBER.findall(text)):
        if _mentioned(number, digits):
            continue
        value = int(number.replace(",", "")) if "." not in number else len(_NUMBER_WORDS)
        if value < smallest and "." not in number:
            continue
        word = _NUMBER_WORDS[value] if value < len(_NUMBER_WORDS) else ""
        if not word or not re.search(rf"\b{word}\b", sources, re.IGNORECASE):
            missing.append(number)
    return missing


def missing_names(text: str, sources: str) -> list[str]:
    """Names such as ``Standard_v2`` or ``HorizonDB`` that the sources do not know."""

    def squash(value: str) -> str:
        return re.sub(r"[\s._-]+", "", value).casefold()

    known = squash(sources)
    missing = []
    for name in dict.fromkeys(_NAME.findall(text)):
        abbreviation = len(name) <= 5 and name.isalpha() and name.isupper()
        coined = any(letter.isdigit() or letter.isupper() for letter in name[1:]) or "_" in name
        if not coined or abbreviation or name.casefold() in _GENERAL_NAMES:
            continue
        if squash(name) not in known:
            missing.append(name)
    return missing


def _titles(report: UpdateReport) -> list[str]:
    """Titles the writer is responsible for."""
    headings = [match[2] for match in _HEADING_LINE.finditer(report.body)]
    return [report.headline, *headings, *(action.task for action in report.actions)]


def title_issues(titles: Iterable[str], language: str) -> list[str]:
    """Titles that are written as sentences."""
    pattern = _SENTENCE.get(language)

    def is_sentence(title: str) -> bool:
        title = title.strip().rstrip(".。!?")
        plain = language == "ko" and title.endswith("다") and _final(title[-2:-1]) == _FINAL_N
        return plain or bool(pattern and pattern.search(title))

    sentences = [title for title in titles if is_sentence(title)]
    if not sentences:
        return []
    quoted = ", ".join(f'"{title}"' for title in sentences[:5])
    return [
        "A title is a phrase that ends with a noun, not a sentence. Rewrite "
        f"{quoted} and keep what each of them states."
    ]


def heading_issues(body: str, language: str) -> list[str]:
    """Headings such as "지원 대상과 조건", which could stand above any article."""
    topic = _TOPIC_ONLY.get(language, _TOPIC_ONLY[""])
    topics = [
        title
        for _, title in _HEADING_LINE.findall(body)
        if _CHORE.search(title) or (topic.search(title) and not _SAYS_SOMETHING.search(title))
    ]
    if not topics:
        return []
    quoted = ", ".join(f'"{title}"' for title in topics)
    return [f"A heading states the most important fact below it, not its topic. Rewrite {quoted}."]


def as_title(text: str, language: str) -> str:
    """Give a title that is still a sentence the form of a noun: 종료됩니다 becomes 종료됨."""
    title = text.strip().rstrip(".。")
    if language != "ko" or not title_issues([title], language):
        return title
    if _REQUEST_END.search(title):
        noun = title.endswith(("하세요", "하십시오"))
        return _REQUEST_END.sub("" if noun else "기", title).rstrip()
    if title.endswith(("습니다", "는다")):
        stem = title.removesuffix("습니다").removesuffix("는다")
        if _final(stem[-1:]) == _FINAL_B and stem[-1] not in _REGULAR_B:
            return f"{stem[:-1]}{_with_final(stem[-1], 0)}움"
        return f"{stem}음"
    stem = title.removesuffix("니다").removesuffix("다")
    if stem == title:
        return title
    if _final(stem[-1:]) in (0, _FINAL_N, _FINAL_B):
        bare = _with_final(stem[-1], 0)
        return stem[:-1] + _KEEPS_L.get(bare, _with_final(bare, _FINAL_M))
    return f"{stem}음"


def _final(syllable: str) -> int:
    """Position of the final consonant of a Korean syllable; 0 when it has none."""
    index = ord(syllable) - _FIRST_SYLLABLE if syllable else -1
    return index % _FINALS if 0 <= index < _SYLLABLES else 0


def _with_final(syllable: str, final: int) -> str:
    """The same Korean syllable with another final consonant, or none."""
    return chr(ord(syllable) - _final(syllable) + final)


def settle_titles(report: UpdateReport) -> UpdateReport:
    """Make sure that no title of a report is a sentence."""

    def title(text: str) -> str:
        return as_title(text, report.language)

    return report.model_copy(
        update={
            "headline": title(report.headline),
            "body": _HEADING_LINE.sub(lambda match: match[1] + title(match[2]), report.body),
            "impact_groups": [
                group.model_copy(update={"label": title(group.label)})
                for group in report.impact_groups
            ],
            "figures": [
                figure.model_copy(update={"title": title(figure.title)})
                for figure in report.figures
            ],
            "actions": [
                action.model_copy(update={"task": title(action.task)}) for action in report.actions
            ],
        }
    )


def _all_text(report: UpdateReport) -> str:
    parts: list[str] = [report.headline, report.summary, report.body, report.environment]
    parts += report.open_questions
    for action in report.actions:
        parts += [action.task, action.why, *action.steps, action.caution, action.deadline]
    return "\n".join(parts)


def _length(text: str, language: str) -> int:
    plain = re.sub(r"\]\([^)]*\)|[#*`\[\]]", "", text).strip()
    return len(plain) if language in ("ko", "ja") else len(plain.split())


def _unnamed_owners(report: UpdateReport) -> list[str]:
    """Resources mentioned in a text field that does not name their subscription."""
    fields = [report.environment, *(action.task for action in report.actions)]
    missing: dict[str, None] = {}
    for group in report.impact_groups:
        for resource in group.resources[:MAX_CHECKED_NAMES]:
            if not resource.subscription_name:
                continue
            name = re.compile(rf"{_BEFORE}{re.escape(resource.name)}{_AFTER}")
            for text in fields:
                if name.search(text) and resource.subscription_name not in text:
                    missing[resource.display_name] = None
    return list(missing)


def text_issues(text: str, sources: str, language: str) -> list[str]:
    """Problems that any text in front of the reader can have, in the article or in a figure."""
    issues = [
        f"The date {value} does not appear in the sources; correct or remove it."
        for value in _ungrounded_dates(text, dates_in(sources))
    ]
    issues += [
        f"'{value}' does not appear in the sources; correct or remove it."
        for value in _ungrounded_quantities(text, sources)
    ]
    process = sorted({match[0] for match in _PROCESS_WORDS.finditer(text)})
    if process:
        issues.append(f"Do not mention how the article was made: {', '.join(process)}.")
    # 문서에 나오는 제품 이름(예: Application Gateway V2)은 식별자가 아니다.
    product_names = set(_LEAKED_ID.findall(re.sub(r"\[[DVQG]\d+\]", "", sources)))
    leaked = sorted(set(_LEAKED_ID.findall(text)) - product_names)
    if leaked:
        issues.append(f"Ids are not visible to the reader: {', '.join(leaked)}. Name the page.")
    if language == "ko":
        for pattern, advice in _KOREAN_PHRASES:
            hits = list(dict.fromkeys(match[0] for match in pattern.finditer(text)))
            if hits:
                quoted = ", ".join(f'"{hit}"' for hit in hits[:4])
                issues.append(f"{advice}: {quoted}")
    return issues


def find_issues(report: UpdateReport, sources: str) -> list[str]:
    """List what the writer has to correct before the report can be published.

    Args:
        report: Converted draft.
        sources: Announcement, documents, and environment data the writer was given.
    """
    issues: list[str] = []
    language = report.language
    shortest, longest, environment_limit = _LENGTHS.get(language, _LENGTHS[""])
    unit = "characters" if language in ("ko", "ja") else "words"
    size = _length(report.body, language)
    if size > longest:
        issues.append(
            f"body has {size} {unit}. Leave out the least important content until it has at most "
            f"{int(longest * 0.85)}."
        )
    elif size < shortest:
        issues.append(f"body has only {size} {unit}; a newcomer cannot follow it yet.")
    if report.reading_time > MAX_READING_TIME and size <= longest:
        excess = 1 - MAX_READING_TIME * 0.95 / report.reading_time
        issues.append(
            "With its call to action the article takes longer than two minutes to read. Merge "
            "actions with the same steps, shorten steps and body, and use about "
            f"{excess * 100:.0f}% less text."
        )
    if _length(report.environment, language) > environment_limit:
        issues.append(f"environment is longer than {environment_limit} {unit}; keep what matters.")
    headings = re.findall(r"(?m)^#+ .+$", report.body)
    if not 1 <= len(headings) <= 4 or any(not item.startswith("### ") for item in headings):
        issues.append("body needs two or three '### ' headings and no other heading level.")
    if re.search(r"(?<!\()https?://", report.body + report.environment):
        issues.append("Replace raw URLs with links to document ids.")
    if not re.search(r"\]\(https?://", report.body):
        issues.append(
            "body links no statement to its source. Make the words of two to five statements a "
            "link, as in [supported until May 2029](D3); do not append ids or titles."
        )
    if not report.references:
        issues.append("references is empty; name the documents the article is based on.")

    issues += title_issues(_titles(report), language) + heading_issues(report.body, language)
    issues += text_issues(f"{_all_text(report)}\n{report.effective_date}", sources, language)

    if report.relevance == RelevanceStatus.NOT_RELEVANT and report.actions:
        issues.append("Nothing here is affected, so actions must be empty.")
    if report.category == "retirement" and not report.actions:
        if report.relevance == RelevanceStatus.RELEVANT:
            issues.append("Existing resources lose support, so the article needs a call to action.")
        elif report.relevance == RelevanceStatus.UNKNOWN:
            issues.append(
                "Only the owners can tell whether they use what ends here, so the article needs "
                "one action: where they look and what they do by the deadline if they use it."
            )
    for name in _unnamed_owners(report)[:5]:
        issues.append(f"Name the subscription together with the resource: `{name}`.")
    groups = {group.id for group in report.impact_groups}
    for action in report.actions:
        unknown = [item for item in action.targets if item not in groups]
        if unknown or (groups and not action.targets):
            issues.append(
                f"targets of action '{action.task[:40]}' must be impact group ids "
                f"({', '.join(sorted(groups)) or 'there are none'})."
            )
        problem = command_problem(action, report)
        if problem:
            issues.append(f"command of action '{action.task[:40]}': {problem}")
    return issues


def command_problem(action: ActionItem, report: UpdateReport) -> str:
    """Why a command must not be shown without further review, or an empty string."""
    if not action.command:
        return ""
    resources = [
        resource
        for group in report.impact_groups
        if group.id in action.targets
        for resource in group.resources
    ]
    if len(resources) != 1:
        return "a command is only useful for a single resource; describe the step in words instead."
    known_names = {
        name.casefold()
        for resource in resources
        for name in (*resource.name.split("/"), resource.resource_group)
    }
    placeholder = _PLACEHOLDER.search(action.command)
    if placeholder:
        return f"contains the placeholder '{placeholder[0]}'; describe the step in words instead."
    destructive = _DESTRUCTIVE.search(action.command)
    if destructive:
        return (
            f"'{destructive[0].strip()}' interrupts or deletes; describe the step in words instead."
        )
    named = re.findall(
        r"(?:--name|--resource-group|--server|--account-name|-n|-g)[ =]+[\"']?([\w.()-]+)",
        action.command,
    )
    if not named:
        return "does not name the resource it changes."
    unknown = [name for name in named if name.casefold() not in known_names]
    return f"uses unknown names: {', '.join(unknown)}." if unknown else ""


def tidy_text(text: str, language: str) -> str:
    """Correct phrases that have exactly one right form."""
    if language == "ko":
        text = _LINK_AFTER_SENTENCE.sub(r"[\1](\2).", text)
        text = _CASUAL_REQUEST.sub("십시오", text)
        for pattern, wording in _RETIRED:
            text = pattern.sub(wording, text)
    return text


def separate_paragraphs(text: str) -> str:
    """Put an empty line between paragraphs; a model sometimes only starts a new line."""
    lines: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line and lines and lines[-1].strip() and not fenced and not _BOUND_LINE.match(line):
            lines.append("")
        fenced ^= line.lstrip().startswith("```")
        lines.append(line)
    return "\n".join(lines)


def _tidy(report: UpdateReport) -> UpdateReport:
    """Settle small matters of form that need no second opinion of the writer."""
    owned = [
        resource
        for group in report.impact_groups
        for resource in group.resources[:MAX_CHECKED_NAMES]
        if resource.subscription_name
    ]

    def tidy(text: str) -> str:
        for resource in owned:
            if resource.name in text:
                reversed_name = (
                    rf"{re.escape(resource.name)} ?\({re.escape(resource.subscription_name)}\)"
                )
                text = re.sub(reversed_name, resource.display_name, text)
        return tidy_text(text, report.language)

    fields = ("task", "why", "caution", "rollback")
    tidied = report.model_copy(
        update={
            "headline": tidy(report.headline),
            "summary": tidy(report.summary),
            "body": separate_paragraphs(tidy(report.body)),
            "environment": tidy(report.environment),
            "open_questions": [tidy(item) for item in report.open_questions],
            "impact_groups": [
                group.model_copy(update={"label": tidy(group.label)})
                for group in report.impact_groups
            ],
            "actions": [
                action.model_copy(
                    update={
                        **{field: tidy(getattr(action, field)) for field in fields},
                        "steps": [tidy(step) for step in action.steps],
                    }
                )
                for action in report.actions
            ],
        }
    )
    return settle_titles(tidied)


def finalize(report: UpdateReport, sources: str, disclosure: str) -> tuple[UpdateReport, list[str]]:
    """Remove what could not be verified after the rewrite and disclose the rest.

    Args:
        report: Report after the writer's correction.
        sources: Material the writer was given.
        disclosure: Sentence template with ``{values}`` in the report language.

    Returns:
        The publishable report and a list of what was changed.
    """
    changes: list[str] = []
    groups = {group.id for group in report.impact_groups}
    known_dates = dates_in(sources)
    updates: dict[str, object] = {}

    if report.effective_date and _ungrounded_dates(report.effective_date, known_dates):
        updates["effective_date"] = ""
        changes.append("effective_date removed")
    actions = [] if report.relevance == RelevanceStatus.NOT_RELEVANT else list(report.actions)
    for index, action in enumerate(actions):
        fixes: dict[str, object] = {}
        if action.deadline and _ungrounded_dates(action.deadline, known_dates):
            fixes["deadline"] = ""
        targets = [item for item in action.targets if item in groups]
        if targets != action.targets:
            fixes["targets"] = targets
        if command_problem(action, report):
            fixes.update(command="", command_withheld=True)
        if fixes:
            actions[index] = action.model_copy(update=fixes)
            changes.append(f"action {index + 1}: {', '.join(fixes)}")
    if actions != report.actions:
        updates["actions"] = actions
    report = _tidy(report.model_copy(update=updates) if updates else report)

    text = _all_text(report)
    unverified = _ungrounded_dates(text, known_dates) + _ungrounded_quantities(text, sources)
    if unverified:
        values = ", ".join(dict.fromkeys(unverified))
        note = disclosure.format(values=values)
        report = report.model_copy(update={"open_questions": [*report.open_questions, note]})
        changes.append(f"disclosed unverified values: {values}")
    return report, changes
