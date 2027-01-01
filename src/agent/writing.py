"""Writing step: the draft contract, its request, and the conversion into a report.

The writer refers to documents by id (``D3``) and names resources that the research step
returned. URLs and resource rows are filled in here, so they cannot be invented. Figures are
added afterwards by :mod:`src.agent.illustrating`.
"""

from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.agent.checks import separate_paragraphs, settle_titles, title_issues
from src.agent.documents import Document, DocumentLibrary
from src.agent.illustrating import scene_problems
from src.agent.instructions import label_rules, language_rules
from src.agent.models import (
    FIGURE_MARK,
    ActionItem,
    ImpactGroup,
    Level,
    Reference,
    UpdateCategory,
    UpdateReport,
    count_affected,
)
from src.agent.research import ResearchNotes, ResearchSession, render_query
from src.rss.parser import AzureUpdate

_HEADING = re.compile(r"(?m)^#+ (.+)$")
_ANY_MARK = re.compile(r"[ \t]*\[\[F\d+\]\]")
_NUMBERED_LABEL = re.compile(r"\s*\[(\d+)\]\s*(.*\S)\s*", re.DOTALL)
# [words](D1), and with more than one id also [words](D1, D2) and [words][D1].
_DOCUMENT_LINK = re.compile(r"\[(?!D\d+\])([^\[\]]+)\][(\[](D\d+)(?:\s*,\s*D\d+)*[)\]]")
_LINKED_CHARS = {"ko": (24, 9), "": (40, 20)}  # longest link, least that is kept of a longer one
# Citations instead of links: [D1], (D1, D2), and ([D1], [D2]).
_BARE_DOCUMENT = re.compile(
    r"\s*(?:\(\s*\[D\d+\](?:\s*,?\s*\[D\d+\])*\s*\)|[\[(]D\d+(?:\s*,\s*D\d+)*[\])])"
)
# An id used as a word, as in "see D15"; VM sizes such as "D2 v3" are not ids.
_NAMED_DOCUMENT = re.compile(r"(?<![\w./(\[-])D\d{1,3}(?![\w/)\]-])(?! ?v\d)", re.ASCII)


def linked_words(label: str, language: str) -> tuple[str, str]:
    """Split the words of a long link into plain text and the last few words, which are linked.

    A link over a whole sentence underlines several lines. What the source confirms is mostly said
    at the end. Names and dates are never divided.
    """
    longest, kept = _LINKED_CHARS.get(language, _LINKED_CHARS[""])
    if len(label) > longest:
        for space in reversed(list(re.finditer(" +", label))):
            lead, words = label[: space.start()], label[space.end() :]
            marked = lead.count("`") % 2 or lead.count("**") % 2
            named = language == "ko" and re.search(r"[A-Za-z\d]$|\d[년월]$", lead)
            if len(words) >= kept and not marked and not named:
                return label[: space.end()], words
    return "", label


class _Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftAction(_Draft):
    """Action as written by the writer."""

    task: str
    why: str
    deadline: str = Field(description="YYYY-MM-DD or empty.")
    targets: list[str] = Field(description="Ids of the impact groups concerned, such as G1.")
    steps: list[str]
    command: str
    caution: str
    rollback: str
    document: str = Field(description="Id of the document that describes the procedure.")


class DraftReference(_Draft):
    """Document the article is based on."""

    document: str = Field(description="Document id such as D1.")
    note: str = Field(description="What the reader finds there, a few words.")


class Draft(_Draft):
    """Answer of the writer."""

    headline: str
    summary: str
    body: str
    environment: str
    actions: list[DraftAction]
    open_questions: list[str]
    references: list[DraftReference]
    category: UpdateCategory
    importance: Level
    impact_level: Level
    effective_date: str


def announcement_text(update: AzureUpdate) -> str:
    """The announcement as published, with the metadata of the release feed."""
    published = update.published_date.date().isoformat() if update.published_date else "unknown"
    facts = [
        f"Title: {update.title}",
        f"Published: {published}",
        f"Services: {', '.join(update.azure_services) or 'not stated'}",
        f"Stage: {update.status or update.update_type or 'not stated'}",
    ]
    if update.milestones:
        facts.append(f"Milestones: {'; '.join(update.milestones)}")
    return "\n".join([*facts, "", update.detail_description or update.description])


def writer_documents(library: DocumentLibrary, notes: ResearchNotes) -> list[Document]:
    """Documents given to the writer: the researcher's choice after the announcement's links."""
    ids = [document.id for document in library.linked_documents()]
    ids += [library.resolve(item) for item in notes.documents]
    documents = (library.documents.get(item) for item in dict.fromkeys(ids))
    return [document for document in documents if document is not None and document.content]


def writing_material(
    *,
    announcement: str,
    library: DocumentLibrary,
    documents: list[Document],
    session: ResearchSession,
    notes: ResearchNotes,
    groups: list[ImpactGroup],
    organization: str,
    environment: str,
) -> str:
    """Everything the article may rely on; the checks compare the draft with this text."""
    findings = [
        f"- {finding.statement} [{', '.join(finding.evidence)}]" for finding in notes.findings
    ]
    unknowns = [f"- {item}" for item in notes.unknowns]
    rows = [f"{record.purpose}\n{render_query(record)}" for record in session.cited_queries(notes)]
    reads = [
        text
        for path, text in session.arm_reads.items()
        if any(path in item for finding in notes.findings for item in finding.evidence)
    ]
    sections: list[tuple[str, str]] = [
        ("Organization", organization),
        ("Environment profile", environment),
        ("Azure Update", announcement),
        ("Documents", library.writer_text(documents) or "No document could be read."),
        ("Relation to the environment", notes.relevance.value),
        ("Impact groups", describe_groups(groups) or "None."),
        ("Findings in the environment", "\n".join(findings) or "None."),
        ("Environment data behind the findings", "\n\n".join([*rows, *reads])),
        ("Not established", "\n".join(unknowns)),
    ]
    return "\n\n".join(f"## {title}\n{text}" for title, text in sections if text)


def describe_groups(groups: list[ImpactGroup]) -> str:
    """All impact groups; the writer cannot add up subscriptions that are in several of them."""
    described = [describe_group(group) for group in groups]
    if len(groups) > 1:
        resources, subscriptions = count_affected(groups)
        described.append(
            f"All groups together: {resources} resource(s) in {subscriptions} subscription(s)"
        )
    return "\n".join(described)


def describe_group(group: ImpactGroup) -> str:
    """Size, distribution, and examples of an impact group for the writer."""
    shares = ", ".join(f"{item.name} {item.resources}" for item in group.subscriptions[:8])
    if group.subscription_count > 8:
        shares += f", and {group.subscription_count - 8} more subscriptions"
    examples = "; ".join(
        resource.display_name
        + (
            f" ({', '.join(f'{k}={v}' for k, v in resource.settings.items())})"
            if resource.settings
            else ""
        )
        for resource in group.resources[:12]
    )
    breakdown = ", ".join(f"{name} {number}" for name, number in group.name_breakdown)
    parts = f"  By stage or unit in the subscription name: {breakdown}\n" if breakdown else ""
    return (
        f"[{group.id}] {group.label}: {group.resource_count} resource(s) in "
        f"{group.subscription_count} subscription(s)\n  Largest subscriptions: {shares}\n{parts}"
        f"  Resources: {examples}" + (" ..." if group.resource_count > 12 else "")
    )


def writing_request(material: str, language: str, today: str) -> str:
    """Request for the writer; the unchanging rules lead so that prompt caching applies."""
    return f"## Writing rules\n{language_rules(language)}\n\n{material}\n\n## Today\n{today}"


def revision_request(request: str, draft: Draft, issues: list[str]) -> str:
    """Ask for a corrected draft while keeping the original material as shared prefix."""
    return (
        f"{request}\n\n## Your previous draft\n{draft.model_dump_json()}\n\n"
        "## Corrections\nReturn the complete article again with these problems solved. Keep "
        "everything else as it is.\n" + "\n".join(f"- {issue}" for issue in issues)
    )


def to_report(
    draft: Draft,
    *,
    update: AzureUpdate,
    language: str,
    library: DocumentLibrary,
    groups: list[ImpactGroup],
    notes: ResearchNotes,
    trace_id: str,
) -> UpdateReport:
    """Resolve the ids of a draft into links and resource rows."""

    def document(document_id: str) -> Optional[Document]:
        return library.documents.get(library.resolve(document_id.strip("[] ")))

    def link(match: re.Match[str]) -> str:
        target = document(match[2])
        if target is None:
            return match[1]
        named = match[1] == target.title
        lead, words = ("", match[1]) if named else linked_words(match[1], language)
        return f"{lead}[{words}]({target.url})"

    def title(match: re.Match[str]) -> str:
        target = document(match[0])
        return f"[{target.title}]({target.url})" if target else match[0]

    def prose(text: str) -> str:
        text = _BARE_DOCUMENT.sub("", _DOCUMENT_LINK.sub(link, text))
        return _NAMED_DOCUMENT.sub(title, text).strip()

    references: dict[str, Reference] = {}
    for entry in draft.references:
        target = document(entry.document)
        if target is not None and target.content:
            references.setdefault(
                target.url, Reference(title=target.title, url=target.url, note=entry.note)
            )

    actions = []
    for action in draft.actions:
        target = document(action.document)
        actions.append(
            ActionItem(
                task=prose(action.task),
                why=prose(action.why),
                deadline=action.deadline.strip(),
                targets=[item.strip("[] ") for item in action.targets],
                steps=[prose(step) for step in action.steps],
                command=action.command.strip(),
                caution=prose(action.caution),
                rollback=prose(action.rollback),
                reference_url=target.url if target else "",
            )
        )

    return UpdateReport(
        update_id=update.id,
        update_title=update.title,
        language=language,
        headline=draft.headline.strip().rstrip(".。"),
        summary=draft.summary.strip(),
        category="retirement" if update.update_type == "Retirement" else draft.category,
        importance=draft.importance,
        impact_level=draft.impact_level,
        relevance=notes.relevance,
        effective_date=draft.effective_date.strip(),
        body=prose(_ANY_MARK.sub("", draft.body)),
        environment=prose(draft.environment),
        impact_groups=groups,
        actions=actions,
        open_questions=[prose(item) for item in draft.open_questions],
        references=list(references.values()),
        trace_id=trace_id,
    )


TRANSLATED_ACTION_FIELDS = ("task", "why", "steps", "caution", "rollback")


def translation_request(report: UpdateReport, language: str) -> str:
    """Ask the writer to carry a finished article into another language."""
    draft = Draft(
        headline=report.headline,
        summary=report.summary,
        body=report.body,
        environment=report.environment,
        actions=[
            DraftAction(
                task=action.task,
                why=action.why,
                deadline=action.deadline,
                targets=action.targets,
                steps=action.steps,
                command=action.command,
                caution=action.caution,
                rollback=action.rollback,
                document="",
            )
            for action in report.actions
        ],
        open_questions=report.open_questions,
        references=[
            DraftReference(document=str(index), note=reference.note)
            for index, reference in enumerate(report.references)
        ],
        category=report.category,
        importance=report.importance,
        impact_level=report.impact_level,
        effective_date=report.effective_date,
    )
    labels = "\n".join(f"[{number}] {label}" for number, label in enumerate(_labels(report), 1))
    return (
        "## Task\nThe article below is finished and approved. Write it again in the report "
        "language as if it had been written in it. Keep every fact, the paragraphs, the lines "
        "[[F1]], [[F2]] and so on, Markdown links with their URLs, names, commands, and all field "
        "values that are not prose exactly as they are. Do not add or drop anything.\n\n"
        f"## Writing rules\n{language_rules(language)}\n\n"
        f"## Article\n{draft.model_dump_json()}\n\n"
        "## Labels\nThe names of the resource groups and the words in tables and pictures. Append "
        "a translation of each label to open_questions, after the existing entries, one entry per "
        "label, and begin it with the same number in brackets. Labels stay as short as they are, "
        "because a picture has no room for more; product names, numbers and units do not change.\n"
        f"{label_rules(language)}\n\n{labels or 'None.'}"
    )


def _labels(report: UpdateReport) -> list[str]:
    """Texts outside of the prose: names of impact groups and everything written in figures."""
    labels = [group.label for group in report.impact_groups]
    return labels + [text for figure in report.figures for text in figure.texts]


def translation_problems(report: UpdateReport, answer: str, language: str) -> str:
    """Correction for a translation that misses something or does not fit into the pictures."""
    try:
        draft = Draft.model_validate_json(answer)
        translated = apply_translation(report, draft, language)
    except ValidationError:
        return ""  # reported when the final answer is read
    except ValueError as error:
        problems = [str(error)]
    else:
        problems = [
            problem for figure in translated.figures for problem in scene_problems(figure, language)
        ]
        titles = [draft.headline, *_HEADING.findall(draft.body)]
        titles += [action.task for action in draft.actions]
        titles += [group.label for group in translated.impact_groups]
        titles += [figure.title for figure in translated.figures]
        problems += title_issues(titles, language)
    if not problems:
        return ""
    return "Return the complete article again with these problems solved.\n" + "\n".join(
        f"- {problem}" for problem in problems
    )


def apply_translation(report: UpdateReport, draft: Draft, language: str) -> UpdateReport:
    """Take over translated prose only; facts, links' targets, and commands stay untouched.

    Raises:
        ValueError: The translation does not have the structure of the original article.
    """
    split = len(report.open_questions)
    labels: dict[int, str] = {}
    for entry in draft.open_questions[split:]:
        numbered = _NUMBERED_LABEL.fullmatch(entry)
        if numbered:
            labels[int(numbered[1])] = numbered[2]
    expected = list(range(1, len(_labels(report)) + 1))
    missing = [f"[{number}]" for number in expected if number not in labels]
    if missing:
        raise ValueError(f"open_questions lacks the labels {', '.join(missing[:20])}")
    if (
        len(draft.actions) != len(report.actions)
        or len(draft.references) != len(report.references)
        or len(draft.open_questions) != split + len(expected)
    ):
        raise ValueError(
            "actions, references and open_questions need exactly the entries of the original"
        )
    # What is no sentence in the original does not become one.
    texts = iter(
        labels[number] if label.endswith((".", "。")) else labels[number].rstrip(".。")
        for number, label in enumerate(_labels(report), start=1)
    )
    groups = [group.model_copy(update={"label": next(texts)}) for group in report.impact_groups]
    figures = [figure.with_texts([next(texts) for _ in figure.texts]) for figure in report.figures]
    translated = report.model_copy(
        update={
            "language": language,
            "headline": draft.headline.strip().rstrip(".。"),
            "summary": draft.summary.strip(),
            "body": _with_figures(separate_paragraphs(draft.body.strip()), report.body),
            "environment": draft.environment.strip(),
            "open_questions": draft.open_questions[:split],
            "figures": figures,
            "actions": [
                original.model_copy(
                    update={name: getattr(item, name) for name in TRANSLATED_ACTION_FIELDS}
                )
                for original, item in zip(report.actions, draft.actions)
            ],
            "references": [
                original.model_copy(update={"note": item.note})
                for original, item in zip(report.references, draft.references)
            ],
            "impact_groups": groups,
        }
    )
    return settle_titles(translated)


def _with_figures(body: str, original: str) -> str:
    """Put figure lines that a translation left out or moved back to where the original has them.

    Raises:
        ValueError: The paragraphs do not correspond, so nothing tells where a figure belongs.
    """
    lines = [line.strip() for line in original.splitlines() if line.strip()]
    marks = [line for line in lines if FIGURE_MARK.fullmatch(line)]
    found = [mark.strip() for mark in _ANY_MARK.findall(body)]
    if found == marks and len(FIGURE_MARK.findall(body)) == len(marks):
        return body
    text = [line for line in _ANY_MARK.sub("", body).splitlines() if line.strip()]
    if len(text) != len(lines) - len(marks):
        raise ValueError(
            f"body needs the lines {', '.join(marks)} where the original has them, each on its own"
        )
    rest = iter(text)
    return separate_paragraphs("\n".join(line if line in marks else next(rest) for line in lines))
