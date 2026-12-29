"""Writing step: the draft contract, its request, and the conversion into a report.

The writer refers to documents and images by id (``D3``, ``V2``) and names resources that the
research step returned. URLs and resource rows are filled in here, so they cannot be invented.
"""

from __future__ import annotations

import json
import re
from typing import Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.agent.documents import Document, DocumentLibrary, Visual
from src.agent.instructions import language_rules
from src.agent.models import (
    FIGURE_MARK,
    ActionItem,
    Figure,
    FigureKind,
    FigurePoint,
    FlowLane,
    ImpactGroup,
    Level,
    Reference,
    UpdateCategory,
    UpdateReport,
)
from src.agent.research import ResearchNotes, ResearchSession, render_query
from src.rss.parser import AzureUpdate

MAX_FIGURES = 2
MAX_LISTED_VISUALS = 40
_INLINE_MARK = re.compile(r"[ \t]*(\[\[F\d+\]\])[ \t]*")
_DOCUMENT_LINK = re.compile(r"\[([^\]]+)\]\((D\d+)\)")
# Citations instead of links: [D1], (D1, D2), and ([D1], [D2]).
_BARE_DOCUMENT = re.compile(
    r"\s*(?:\(\s*\[D\d+\](?:\s*,?\s*\[D\d+\])*\s*\)|[\[(]D\d+(?:\s*,\s*D\d+)*[\])])"
)
# An id used as a word, as in "see D15"; VM sizes such as "D2 v3" are not ids.
_NAMED_DOCUMENT = re.compile(r"(?<![\w./(\[-])D\d{1,3}(?![\w/)\]-])(?! ?v\d)", re.ASCII)


class _Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftFigure(_Draft):
    """Figure as requested by the writer."""

    id: str = Field(description="F1 or F2, matching the [[F1]] line in the body.")
    kind: FigureKind
    title: str
    caption: str
    image: str = Field(description="Image id such as V3 for kind image, otherwise empty.")
    columns: list[str] = Field(description="Column headers for kind comparison.")
    rows: list[list[str]] = Field(description="Rows for kind comparison.")
    lanes: list[FlowLane] = Field(description="One or two lanes for kind flow.")
    points: list[FigurePoint] = Field(description="Points for kind timeline or bars.")
    unit: str = Field(description="Unit of the values for kind bars.")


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
    figures: list[DraftFigure]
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
        ("Available images", _visual_list(library.visuals_of(documents))),
        ("Relation to the environment", notes.relevance.value),
        ("Impact groups", "\n".join(describe_group(group) for group in groups) or "None."),
        ("Findings in the environment", "\n".join(findings) or "None."),
        ("Environment data behind the findings", "\n\n".join([*rows, *reads])),
        ("Not established", "\n".join(unknowns)),
    ]
    return "\n\n".join(f"## {title}\n{text}" for title, text in sections if text)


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


def _visual_list(visuals: Iterable[Visual]) -> str:
    lines = []
    for visual in list(visuals)[:MAX_LISTED_VISUALS]:
        caption = f" Caption: {visual.caption}" if visual.caption else ""
        lines.append(
            f"- [{visual.id}] in {visual.document}, section '{visual.section}': "
            f"{visual.alt[:300]}{caption}"
        )
    return "\n".join(lines)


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
    """Resolve the ids of a draft into links, images, and resource rows."""

    def document(document_id: str) -> Optional[Document]:
        return library.documents.get(library.resolve(document_id.strip("[] ")))

    def link(match: re.Match[str]) -> str:
        target = document(match[2])
        return f"[{match[1]}]({target.url})" if target else match[1]

    def title(match: re.Match[str]) -> str:
        target = document(match[0])
        return f"[{target.title}]({target.url})" if target else match[0]

    def prose(text: str) -> str:
        text = _BARE_DOCUMENT.sub("", _DOCUMENT_LINK.sub(link, text))
        return _NAMED_DOCUMENT.sub(title, text).strip()

    figures = []
    for item in draft.figures[:MAX_FIGURES]:
        visual = library.visuals.get(item.image.strip("[] ")) if item.kind == "image" else None
        if item.kind == "image" and visual is None:
            continue
        source = library.documents[visual.document] if visual else None
        figures.append(
            Figure(
                id=item.id,
                kind=item.kind,
                title=item.title,
                caption=item.caption,
                image_url=visual.url if visual else "",
                image_alt=visual.alt if visual else "",
                source_title=source.title if source else "",
                source_url=source.url if source else "",
                columns=item.columns,
                rows=item.rows,
                lanes=item.lanes,
                points=item.points,
                unit=item.unit,
            )
        )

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
        body=place_figures(prose(draft.body), [figure.id for figure in figures]),
        figures=figures,
        environment=prose(draft.environment),
        impact_groups=groups,
        actions=actions,
        open_questions=[prose(item) for item in draft.open_questions],
        references=list(references.values()),
        trace_id=trace_id,
    )


def place_figures(body: str, figure_ids: list[str]) -> str:
    """Keep one mark per existing figure and append figures the text forgot to place."""
    seen: set[str] = set()

    def keep(match: re.Match[str]) -> str:
        if match[1] not in figure_ids or match[1] in seen:
            return ""
        seen.add(match[1])
        return f"[[{match[1]}]]"

    text = _INLINE_MARK.sub(r"\n\n\1\n\n", body)
    text = FIGURE_MARK.sub(keep, text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    missing = [f"[[{item}]]" for item in figure_ids if item not in seen]
    return "\n\n".join([text, *missing])


TRANSLATED_ACTION_FIELDS = ("task", "why", "steps", "caution", "rollback")


def translation_request(report: UpdateReport, language: str) -> str:
    """Ask the writer to carry a finished article into another language."""
    draft = Draft(
        headline=report.headline,
        summary=report.summary,
        body=report.body,
        figures=[
            DraftFigure(
                id=figure.id,
                kind=figure.kind,
                title=figure.title,
                caption=figure.caption,
                image="",
                columns=figure.columns,
                rows=figure.rows,
                lanes=figure.lanes,
                points=figure.points,
                unit=figure.unit,
            )
            for figure in report.figures
        ],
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
    labels = json.dumps([group.label for group in report.impact_groups], ensure_ascii=False)
    return (
        "## Task\nThe article below is finished and approved. Write it again in the report "
        "language as if it had been written in it. Keep every fact, the structure, [[F1]] lines, "
        "Markdown links with their URLs, names, dates, commands, and all field values that are "
        "not prose exactly as they are. Do not add or drop anything.\n\n"
        f"## Writing rules\n{language_rules(language)}\n\n"
        f"## Article\n{draft.model_dump_json()}\n\n"
        "## Impact group labels\nAppend a translation of each of these labels to open_questions, "
        f"in this order, after the existing entries:\n{labels}"
    )


def apply_translation(report: UpdateReport, draft: Draft, language: str) -> UpdateReport:
    """Take over translated prose only; facts, links' targets, and commands stay untouched.

    Raises:
        ValueError: The translation does not have the structure of the original article.
    """
    if (
        len(draft.figures) != len(report.figures)
        or len(draft.actions) != len(report.actions)
        or len(draft.references) != len(report.references)
        or len(draft.open_questions) != len(report.open_questions) + len(report.impact_groups)
        or set(FIGURE_MARK.findall(draft.body)) != set(FIGURE_MARK.findall(report.body))
    ):
        raise ValueError("The translated article does not match the structure of the original")
    split = len(report.open_questions)
    return report.model_copy(
        update={
            "language": language,
            "headline": draft.headline.strip(),
            "summary": draft.summary.strip(),
            "body": draft.body.strip(),
            "environment": draft.environment.strip(),
            "open_questions": draft.open_questions[:split],
            "figures": [
                original.model_copy(
                    update={
                        "title": item.title,
                        "caption": item.caption,
                        "columns": item.columns,
                        "rows": item.rows,
                        "lanes": item.lanes,
                        "points": [
                            point.model_copy(update={"value": source.value})
                            for point, source in zip(item.points, original.points)
                        ],
                        "unit": item.unit,
                    }
                )
                for original, item in zip(report.figures, draft.figures)
            ],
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
            "impact_groups": [
                group.model_copy(update={"label": label})
                for group, label in zip(report.impact_groups, draft.open_questions[split:])
            ],
        }
    )
