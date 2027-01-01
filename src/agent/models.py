"""Domain models of an Azure Update explainer.

Shared by the analysis pipeline and the control plane (web app, WebJob, Archive, email).
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from enum import Enum
from typing import Any, Callable, Iterable, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from src.illustration.models import Scene, map_words

Level = Literal["high", "medium", "low"]
UpdateCategory = Literal[
    "retirement",
    "feature_change",
    "new_feature",
    "new_service",
    "region_expansion",
    "preview",
    "sdk_tooling",
    "pricing",
]
# Articles in the Archive may still hold a flow, a timeline, or bars; new ones have scenes.
FigureKind = Literal["scene", "image", "comparison", "flow", "timeline", "bars"]

FIGURE_MARK = re.compile(r"^[ \t]*\[\[(F\d+)\]\][ \t]*$", re.MULTILINE)


class RelevanceStatus(str, Enum):
    """How the change relates to the administrator's environment."""

    RELEVANT = "relevant"
    OPPORTUNITY = "opportunity"
    NOT_RELEVANT = "not_relevant"
    UNKNOWN = "unknown"


class _Model(BaseModel):
    # 보관된 문서에 지금은 없는 필드가 있어도 읽을 수 있어야 한다.
    model_config = ConfigDict(extra="ignore")


class FlowStep(_Model):
    """One box in a flow figure."""

    label: str
    detail: str = ""


class FlowLane(_Model):
    """One left-to-right path, for example the state before or after the change."""

    name: str = ""
    steps: list[FlowStep] = Field(default_factory=list)


class FigurePoint(_Model):
    """One dated event of a timeline or one bar of a chart."""

    label: str
    detail: str = ""
    value: Optional[float] = None


class Figure(_Model):
    """An illustration placed in the article with a ``[[F1]]`` line."""

    id: str
    kind: FigureKind
    title: str
    caption: str = ""
    image_url: str = ""
    image_alt: str = ""
    source_title: str = ""
    source_url: str = ""
    columns: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    lanes: list[FlowLane] = Field(default_factory=list)
    points: list[FigurePoint] = Field(default_factory=list)
    unit: str = ""
    scene: Optional[Scene] = None

    @property
    def texts(self) -> list[str]:
        """Every text a reader sees in and around the figure, in a fixed order."""
        found: list[str] = []

        def note(text: str) -> str:
            found.append(text)
            return text

        map_words(self.model_dump(exclude=_FIGURE_FACTS), note)
        return found

    def with_texts(self, texts: Sequence[str]) -> Figure:
        """The same figure with other texts, for example in another language.

        Raises:
            ValueError: The number of texts is not that of :attr:`texts`.
        """
        rest = list(texts)
        if len(rest) != len(self.texts):
            raise ValueError("The texts do not match the figure")
        words = map_words(self.model_dump(exclude=_FIGURE_FACTS), lambda _: rest.pop(0))
        return Figure.model_validate({**self.model_dump(include=_FIGURE_FACTS), **words})


_FIGURE_FACTS = {"id", "kind", "image_url", "image_alt", "source_title", "source_url"}


class ActionItem(_Model):
    """One thing the operator has to do; absent when the update asks for nothing."""

    task: str
    why: str = ""
    deadline: str = ""
    targets: list[str] = Field(default_factory=list)  # impact group ids, or plain names
    steps: list[str] = Field(default_factory=list)
    command: str = ""
    caution: str = ""
    rollback: str = ""
    reference_url: str = ""
    command_withheld: bool = False


class AffectedResource(_Model):
    """One Azure resource; owners recognize it by its subscription and name."""

    id: str = ""
    name: str
    type: str = ""
    resource_group: str = ""
    subscription_id: str = ""
    subscription_name: str = ""
    location: str = ""
    settings: dict[str, str] = Field(default_factory=dict)

    @property
    def display_name(self) -> str:
        """``subscription / resource``, the form used everywhere in a report."""
        subscription = self.subscription_name or self.subscription_id
        return f"{subscription} / {self.name}" if subscription else self.name


class SubscriptionShare(_Model):
    """How many resources of an impact group one subscription holds."""

    id: str
    name: str
    resources: int


class ImpactGroup(_Model):
    """Resources that the change concerns in the same way.

    Counts come from Resource Graph and stay exact when a group is too large to store every
    resource with the report; ``complete`` is false in that case.
    """

    id: str
    label: str
    resource_count: int
    subscription_count: int
    subscriptions: list[SubscriptionShare] = Field(default_factory=list)
    resources: list[AffectedResource] = Field(default_factory=list)
    complete: bool = True
    kql: str = ""

    @property
    def name_breakdown(self) -> list[tuple[str, int]]:
        """Resources per part of the subscription name that separates a few kinds.

        Many organizations encode the stage or the business unit in subscription names, as in
        ``sub-az01-og0001-prd-order``. The first position with two to six different values that
        every name has is used; the result is empty without such a naming rule.
        """
        split = [(re.split(r"[-_ ]+", item.name), item.resources) for item in self.subscriptions]
        if len(split) < 8:
            return []
        for position in range(min(len(names) for names, _ in split)):
            counts: Counter[str] = Counter()
            for names, resources in split:
                counts[names[position]] += resources
            if 2 <= len(counts) <= 6:
                return counts.most_common()
        return []


def count_affected(groups: Sequence[ImpactGroup]) -> tuple[int, int]:
    """Resources and subscriptions of all groups together; one in two groups counts once."""
    if all(group.complete for group in groups):
        resources = len(
            {
                (resource.id or resource.display_name).casefold()
                for group in groups
                for resource in group.resources
            }
        )
    else:
        resources = sum(group.resource_count for group in groups)
    return resources, len(
        {share.id.casefold() for group in groups for share in group.subscriptions}
    )


class Reference(_Model):
    """An official document used for the article."""

    title: str
    url: str
    note: str = ""


class UpdateReport(_Model):
    """One finished explainer: what changed, what it means here, and what to do."""

    update_id: str
    update_title: str
    language: str = "ko"
    headline: str
    summary: str
    category: UpdateCategory = "new_feature"
    importance: Level = "medium"
    impact_level: Level = "low"
    relevance: RelevanceStatus = RelevanceStatus.UNKNOWN
    effective_date: str = ""
    body: str
    figures: list[Figure] = Field(default_factory=list)
    environment: str = ""
    impact_groups: list[ImpactGroup] = Field(default_factory=list)
    actions: list[ActionItem] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    references: list[Reference] = Field(default_factory=list)
    trace_id: str = ""

    def map_prose(self, change: Callable[[str, str], str]) -> UpdateReport:
        """The same report with every text that was written for the reader changed.

        Args:
            change: Gets the kind of a text, such as ``headline`` or ``step``, and the text. The
                order is that of the article, with the pictures at the end.
        """

        def optional(kind: str, text: str) -> str:
            return change(kind, text) if text.strip() else text

        def action(item: ActionItem) -> ActionItem:
            return item.model_copy(
                update={
                    "task": change("task", item.task),
                    "why": optional("why", item.why),
                    "steps": [change("step", step) for step in item.steps],
                    "caution": optional("caution", item.caution),
                    "rollback": optional("rollback", item.rollback),
                }
            )

        def figure(item: Figure) -> Figure:
            first = ("picture", "caption") if item.caption else ("picture",)
            kinds = [*first, *["part"] * len(item.texts)]
            return item.with_texts([change(kind, text) for kind, text in zip(kinds, item.texts)])

        return self.model_copy(
            update={
                "headline": change("headline", self.headline),
                "summary": change("summary", self.summary),
                "body": change("body", self.body),
                "environment": optional("environment", self.environment),
                "actions": [action(item) for item in self.actions],
                "open_questions": [change("question", item) for item in self.open_questions],
                "impact_groups": [
                    group.model_copy(update={"label": change("group", group.label)})
                    for group in self.impact_groups
                ],
                "references": [
                    item.model_copy(update={"note": optional("reference", item.note)})
                    for item in self.references
                ],
                "figures": [figure(item) for item in self.figures],
            }
        )

    @property
    def applies(self) -> bool:
        """Whether existing resources are affected by, or can benefit from, the change."""
        return self.relevance in (RelevanceStatus.RELEVANT, RelevanceStatus.OPPORTUNITY)

    @property
    def resource_count(self) -> int:
        """Resources concerned by the change; a resource in two groups counts once."""
        return count_affected(self.impact_groups)[0]

    @property
    def subscription_count(self) -> int:
        """Subscriptions that hold a resource concerned by the change."""
        return count_affected(self.impact_groups)[1]

    @property
    def deadline(self) -> str:
        """First day that counts here: of an action, or the end of support of what may be in use."""
        deadlines = [item.deadline for item in self.actions if parse_effective_date(item.deadline)]
        if deadlines:
            return min(deadlines)
        ends = self.category == "retirement" and self.relevance != RelevanceStatus.NOT_RELEVANT
        return self.effective_date if ends and parse_effective_date(self.effective_date) else ""

    @property
    def reading_minutes(self) -> int:
        """Estimated reading time in whole minutes, at least one."""
        return max(1, round(self.reading_time))

    @property
    def reading_time(self) -> float:
        """Estimated minutes to read the prose, including the call to action."""
        text = " ".join([self.summary, self.body, self.environment, *self._action_text()])
        text = re.sub(r"\]\([^)]*\)", "]", text)
        if self.language in ("ko", "ja"):
            return len(re.sub(r"\s+", "", text)) / 550
        return len(text.split()) / 220

    def _action_text(self) -> Iterable[str]:
        for action in self.actions:
            yield " ".join([action.task, action.why, *action.steps, action.caution])


class RoleFit(_Model):
    """How much one update matters to one subscriber's stated responsibility."""

    level: Level
    note: str = ""


_ISO_DATE = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2}))?")


def parse_effective_date(value: str) -> Optional[date]:
    """Parse ``YYYY-MM-DD`` or ``YYYY-MM``; a month counts from its first day."""
    match = _ISO_DATE.fullmatch((value or "").strip())
    if match is None:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3] or 1))
    except ValueError:
        return None


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema of a model in the strict subset accepted by the Responses API."""

    def tighten(node: Any) -> Any:
        if isinstance(node, list):
            return [tighten(item) for item in node]
        if not isinstance(node, dict):
            return node
        cleaned = {
            key: tighten(value)
            for key, value in node.items()
            if key not in {"default", "title"} or isinstance(value, dict)
        }
        if cleaned.get("type") == "object" and "properties" in cleaned:
            cleaned["additionalProperties"] = False
            cleaned["required"] = list(cleaned["properties"])
        return cleaned

    return tighten(model.model_json_schema())
