"""The content of a scene in words, for plain text mails and for readers who do not see it."""

from __future__ import annotations

from typing import Any, Callable, Protocol

from src.i18n.labels import get_labels
from src.illustration.models import (
    CopyScene,
    DatesScene,
    EndScene,
    FilterScene,
    FitScene,
    GrowthScene,
    InsightScene,
    LayersScene,
    RetentionScene,
    RouteScene,
    Scene,
    SplitScene,
    SwapScene,
)
from src.illustration.scenes import date_words

Labels = dict[str, str]
CLOSED = "\u2715"


class _Named(Protocol):
    name: str
    note: str


def describe(scene: Scene, language: str) -> list[str]:
    """Say what the picture shows, one statement per line."""
    tell: Callable[[Any, Labels], list[str]] = _TELLERS[scene.kind]
    lines = tell(scene, get_labels(language))
    if scene.limit:
        lines.append(f"\u26a0 {scene.limit}")
    return [line for line in lines if line]


def _with_note(entry: _Named) -> str:
    return f"{entry.name} ({entry.note})" if entry.note else entry.name


def _amount(value: float, unit: str) -> str:
    gap = " " if unit[:1].isascii() else ""  # "64 TiB", but "7일"
    return f"{value:,.10g}{gap}{unit}".strip()


def _end(scene: EndScene, labels: Labels) -> list[str]:
    runs_on = scene.afterwards == "runs_unsupported"
    ends = labels["scene_support_ends" if runs_on else "scene_service_ends"]
    end = ends.format(date=date_words(scene.end_date, labels))
    lines = [f"{scene.ending}: {end} \u2192 {scene.consequence}"]
    if scene.successor:
        until = date_words(scene.successor_until, labels)
        about = [scene.move, labels["scene_until"].format(date=until) if until else ""]
        told = ", ".join(part for part in about if part)
        lines.append(f"{scene.successor}: {told}" if told else scene.successor)
    return lines


def _growth(scene: GrowthScene, labels: Labels) -> list[str]:
    return [f"{_with_note(entry)}: {_amount(entry.value, scene.unit)}" for entry in scene.amounts]


def _route(scene: RouteScene, labels: Labels) -> list[str]:
    lines = []
    for route in scene.routes:
        way = " \u2192 ".join([scene.start.name, *map(_with_note, route.through)])
        last = CLOSED if route.state == "limited" else "\u2192"
        lines.append(f"{_with_note(route)}: {way} {last} {scene.destination.name}")
    return lines


def _split(scene: SplitScene, labels: Labels) -> list[str]:
    lines = [f"{scene.source.name}: {scene.rule}"]
    for target in scene.targets:
        sign = CLOSED if target.state == "limited" else "\u2192"
        lines.append(f"{sign} {_with_note(target)}")
    return lines


def _copy(scene: CopyScene, labels: Labels) -> list[str]:
    original = _with_note(scene.original)
    copies = [_with_note(copy) for copy in scene.copies]
    lines = []
    for copy in dict.fromkeys(copies):
        count = f"{copies.count(copy)} \u00d7 " if copies.count(copy) > 1 else ""
        lines.append(f"{original} \u2192 {count}{copy}")
    return [*lines, scene.how, scene.failure]


def _filter(scene: FilterScene, labels: Labels) -> list[str]:
    return [
        _with_note(scene.gate),
        f"\u2192 {scene.passes}",
        f"{CLOSED} {scene.stopped}",
        scene.unchecked,
    ]


def _swap(scene: SwapScene, labels: Labels) -> list[str]:
    change = f"{_with_note(scene.outgoing)} \u2192 {_with_note(scene.incoming)}"
    return [f"{scene.stays}: {change}", scene.by]


def _insight(scene: InsightScene, labels: Labels) -> list[str]:
    seen = ", ".join(map(_with_note, scene.visible))
    hidden = f"{CLOSED} {scene.hidden}" if scene.hidden else ""
    return [f"{_with_note(scene.subject)}: {seen}", hidden]


def _layers(scene: LayersScene, labels: Labels) -> list[str]:
    return [f"{index}. {_with_note(layer)}" for index, layer in enumerate(scene.layers, 1)]


def _fit(scene: FitScene, labels: Labels) -> list[str]:
    lines = []
    for part in scene.parts:
        sign = CLOSED if part.state == "limited" else "+"
        lines.append(f"{scene.platform} {sign} {_with_note(part)}")
    return lines


def _retention(scene: RetentionScene, labels: Labels) -> list[str]:
    if scene.order == "consecutive":
        phases = [
            f"{_with_note(entry)}: {_amount(entry.value, scene.unit)}" for entry in scene.periods
        ]
        return [" \u2192 ".join([scene.event, *phases, scene.after]), scene.during]
    lines = []
    for entry in scene.periods:
        kept = f"{_amount(entry.value, scene.unit)}: {scene.during}"
        lines.append(f"{_with_note(entry)}: {scene.event} \u2192 {kept} \u2192 {scene.after}")
    return lines


def _dates(scene: DatesScene, labels: Labels) -> list[str]:
    return [f"{date_words(event.date, labels)}: {_with_note(event)}" for event in scene.events]


_TELLERS: dict[str, Callable[..., list[str]]] = {
    "end": _end,
    "growth": _growth,
    "route": _route,
    "split": _split,
    "copy": _copy,
    "filter": _filter,
    "swap": _swap,
    "insight": _insight,
    "layers": _layers,
    "fit": _fit,
    "retention": _retention,
    "dates": _dates,
}
