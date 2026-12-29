"""Deterministic checks of a finished draft against its sources.

Problems are phrased as corrections for the writer. Whatever survives the single rewrite is
removed or disclosed by :func:`finalize`, never delivered silently.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from src.agent.models import FIGURE_MARK, ActionItem, Figure, RelevanceStatus, UpdateReport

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


def _ungrounded_quantities(text: str, sources: str) -> list[str]:
    digits = sources.replace(",", "")
    missing = []
    for match in _QUANTITY.finditer(text):
        number = match[1].replace(",", "")
        if not re.search(rf"(?<![\d.]){re.escape(number)}(?![\d]|\.\d)", digits):
            missing.append(match[0])
    return list(dict.fromkeys(missing))


def _all_text(report: UpdateReport) -> str:
    parts: list[str] = [report.headline, report.summary, report.body, report.environment]
    parts += report.open_questions
    for action in report.actions:
        parts += [action.task, action.why, *action.steps, action.caution, action.deadline]
    for figure in report.figures:
        parts += [figure.title, figure.caption, *figure.columns]
        parts += [cell for row in figure.rows for cell in row]
        parts += [f"{step.label} {step.detail}" for lane in figure.lanes for step in lane.steps]
        parts += [f"{point.label} {point.detail}" for point in figure.points]
    return "\n".join(parts)


def _length(text: str, language: str) -> int:
    plain = re.sub(r"\]\([^)]*\)|[#*`\[\]]", "", FIGURE_MARK.sub("", text)).strip()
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

    text = _all_text(report)
    known_dates = dates_in(sources)
    for value in _ungrounded_dates(text + "\n" + report.effective_date, known_dates):
        issues.append(f"The date {value} does not appear in the sources; correct or remove it.")
    for value in _ungrounded_quantities(text, sources):
        issues.append(f"'{value}' does not appear in the sources; correct or remove it.")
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
    for figure in report.figures:
        problem = _figure_problem(figure)
        if problem:
            issues.append(f"Figure {figure.id}: {problem}")
    return issues


def _figure_problem(figure) -> str:
    if figure.kind == "comparison":
        if not 2 <= len(figure.columns) <= 4 or not figure.rows:
            return "a comparison needs two to four columns and at least one row."
        if any(len(row) != len(figure.columns) for row in figure.rows):
            return "every row needs one cell per column."
    elif figure.kind == "flow":
        if not figure.lanes or any(not 2 <= len(lane.steps) <= 6 for lane in figure.lanes):
            return "a flow needs one or two lanes with three to five steps."
    elif figure.kind == "timeline" and len(figure.points) < 2:
        return "a timeline needs at least two dated points."
    elif figure.kind == "bars" and sum(point.value is not None for point in figure.points) < 2:
        return "bars need at least two values."
    return ""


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
        if report.language == "ko":
            text = _LINK_AFTER_SENTENCE.sub(r"[\1](\2).", text)
            text = _CASUAL_REQUEST.sub("십시오", text)
            for pattern, wording in _RETIRED:
                text = pattern.sub(wording, text)
        return text

    fields = ("task", "why", "caution", "rollback")
    return report.model_copy(
        update={
            "headline": tidy(report.headline),
            "summary": tidy(report.summary),
            "body": tidy(report.body),
            "environment": tidy(report.environment),
            "open_questions": [tidy(item) for item in report.open_questions],
            "figures": [
                Figure.model_validate(_map_text(figure.model_dump(), tidy))
                for figure in report.figures
            ],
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


def _map_text(value: Any, change: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_map_text(item, change) for item in value]
    if isinstance(value, dict):
        return {key: _map_text(item, change) for key, item in value.items()}
    return value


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
    figures = [figure for figure in report.figures if not _figure_problem(figure)]
    if len(figures) != len(report.figures):
        kept = {figure.id for figure in figures}
        updates["figures"] = figures
        updates["body"] = FIGURE_MARK.sub(
            lambda match: match[0] if match[1] in kept else "", report.body
        )
        changes.append("invalid figure removed")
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
