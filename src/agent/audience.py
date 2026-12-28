"""Restricts a finished report to the resources one reader is responsible for.

The explanation of a change is the same for everybody. What differs is the environment: a
reader with a resource scope sees the impact groups counted again inside that scope, and no
name from outside of it.
"""

from __future__ import annotations

import re
from typing import Callable, Iterable

from src.agent.models import (
    FIGURE_MARK,
    ActionItem,
    ImpactGroup,
    RelevanceStatus,
    UpdateReport,
)
from src.agent.research import build_group
from src.agent.scope import AnalysisScope, analysis_scope_context
from src.i18n.labels import get_labels
from src.services.resource_graph import ResourceGraphService

_SHORTEST_NAME = 4


async def narrow_report(
    report: UpdateReport, scope: AnalysisScope, graph: ResourceGraphService
) -> UpdateReport:
    """Rebuild the environment part of a report inside a scope.

    Args:
        report: Report over the whole environment.
        scope: Boundary of the reader.
        graph: Service that counts the impact groups again.

    Raises:
        Exception: A group could not be evaluated inside the scope. The caller must then
            withhold the report instead of showing the unrestricted one.
    """
    if not scope.is_bounded:
        return report
    groups: list[ImpactGroup] = []
    with analysis_scope_context(scope):
        for group in report.impact_groups:
            result = await graph.query(group.kql)
            narrowed = await build_group(graph, group.id, group.label, result)
            if narrowed is not None:
                groups.append(narrowed)

    labels = get_labels(report.language)
    if groups:
        environment = labels["environment_in_scope"].format(
            resources=f"{sum(group.resource_count for group in groups):,}",
            subscriptions=len({share.id for group in groups for share in group.subscriptions}),
        )
    else:
        environment = labels["environment_out_of_scope"]
    outside = _outside_names(report.impact_groups, groups)
    figures = [figure for figure in report.figures if not outside(figure.model_dump_json())]
    shown = {figure.id for figure in figures}
    body = "\n\n".join(part for part in report.body.split("\n\n") if not outside(part))
    return report.model_copy(
        update={
            "body": FIGURE_MARK.sub(lambda mark: mark[0] if mark[1] in shown else "", body).strip(),
            "figures": figures,
            "environment": environment,
            "impact_groups": groups,
            "actions": _narrow_actions(report.actions, groups, outside),
            "open_questions": [item for item in report.open_questions if not outside(item)],
            "relevance": report.relevance if groups else RelevanceStatus.NOT_RELEVANT,
            "impact_level": report.impact_level if groups else "low",
        }
    )


def _narrow_actions(
    actions: Iterable[ActionItem], groups: list[ImpactGroup], outside: Callable[[str], bool]
) -> list[ActionItem]:
    if not groups:
        return []
    remaining = {group.id for group in groups}
    kept = []
    for action in actions:
        targets = [target for target in action.targets if target in remaining]
        if (action.targets and not targets) or outside(action.task):
            continue
        changes = {
            name: "" if outside(getattr(action, name)) else getattr(action, name)
            for name in ("why", "command", "caution", "rollback")
        }
        steps = [step for step in action.steps if not outside(step)]
        kept.append(action.model_copy(update={**changes, "targets": targets, "steps": steps}))
    return kept


def _outside_names(
    everything: Iterable[ImpactGroup], inside: Iterable[ImpactGroup]
) -> Callable[[str], bool]:
    """Build a test for names of resources and subscriptions that lie outside the scope."""

    def collect(groups: Iterable[ImpactGroup]) -> set[str]:
        names: set[str] = set()
        for group in groups:
            names.update(share.name for share in group.subscriptions)
            for item in group.resources:
                names.update((item.name, item.resource_group, item.subscription_name))
        return {name.casefold() for name in names if len(name) >= _SHORTEST_NAME}

    hidden = collect(everything) - collect(inside)
    phrases = [name for name in hidden if not re.fullmatch(r"[\w-]+", name)]

    def mentions(text: str) -> bool:
        lowered = text.casefold()
        words = set(re.findall(r"[\w-]+", lowered))
        # 한국어는 이름 바로 뒤에 조사가 붙으므로 ASCII로 된 부분만 따로 비교한다.
        words.update(re.findall(r"[a-z0-9_-]+", lowered))
        return not hidden.isdisjoint(words) or any(name in lowered for name in phrases)

    return mentions
