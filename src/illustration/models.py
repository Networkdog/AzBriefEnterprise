"""What a scene shows. The words and facts come from the writer of a figure, the drawing from code.

Every scene stands for one verb of the visual-explanation skill: support ends, a limit grows,
traffic takes a route. The docstrings and field descriptions are part of the answer schema of the
illustrator agent, so they say when a scene fits and what it claims.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any, Callable, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

ObjectName = Literal[
    "app",
    "server",
    "database",
    "disk",
    "container",
    "function",
    "network",
    "internet",
    "cloud",
    "datacenter",
    "user",
    "agent",
    "ai_model",
    "chip",
    "key",
    "lock",
    "certificate",
    "shield",
    "identity",
    "document",
    "table",
    "folder",
    "library",
    "checklist",
    "code",
    "chart",
    "gauge",
    "alert",
    "message",
    "question",
    "mail",
    "clock",
    "calendar",
    "cost",
    "search",
    "settings",
    "tool",
    "connector",
    "link",
    "filter",
    "threat",
    "laptop",
    "test",
    "sync",
    "trash",
]
State = Literal["existing", "new", "limited"]

LONGEST_UNIT = 12  # USD/GB/month
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2}))?")
# Fields whose value is not a text that a reader sees.
_NOT_WORDS = frozenset(
    "kind object state afterwards end_date successor_until date order holds ends_with "
    "division".split()
)

_NAME = "Its name, one to three words."
_NOTE = "One condition or number that belongs to it, a few words. Empty when there is none."
_STATE = (
    "existing: was there before and stays (gray). new: what the change adds or makes possible "
    "(blue). limited: blocked, excluded, not supported or ending (violet)."
)
_DATE = "YYYY-MM-DD, or YYYY-MM when only the month is known."


class _Model(BaseModel):
    # Stored articles must stay readable after a field has been dropped.
    model_config = ConfigDict(extra="ignore")


class Thing(_Model):
    """Something drawn as an object, with its name."""

    name: str = Field(description=_NAME)
    note: str = Field(default="", description=_NOTE)
    object: ObjectName = Field(description="What it looks like in the picture.")
    state: State = Field(default="existing", description=_STATE)


class Entry(_Model):
    """A name with a condition, drawn as a row, a layer, or a stretch of time."""

    name: str = Field(description=_NAME)
    note: str = Field(default="", description=_NOTE)
    state: State = Field(default="existing", description=_STATE)


# The last field of every scene, so that it is chosen after the content is known.
Limit = Annotated[
    str,
    Field(
        description="The one condition that breaks the promise of the picture or decides whether "
        "the reader can use this. One short phrase; empty when there is none."
    ),
]


class EndScene(_Model):
    """Support or a service ends on a date. A roof stands for the support: until the date the
    workload is under it, afterwards it is not. Claims that the successor is supported longer."""

    kind: Literal["end"]
    ending: str = Field(
        description="The version, feature or service that ends, by its name. One to four words."
    )
    end_date: str = Field(description=_DATE)
    afterwards: Literal["runs_unsupported", "stops"] = Field(
        description="What the sources say happens to workloads after the date: they keep running "
        "without support, or they stop working."
    )
    consequence: str = Field(
        description="What is missing or fails from that day on, more precise than 'end of support'."
    )
    successor: str = Field(
        default="", description="What to move to; empty when nothing replaces it."
    )
    successor_until: str = Field(default="", description=f"End of its support. {_DATE} Or empty.")
    move: str = Field(
        default="",
        description="What the owner does before the date, a few words without the date itself.",
    )
    limit: Limit = ""


class Amount(_Model):
    """One quantity that is compared."""

    name: str = Field(description="What has this quantity, for example the tier or 'until now'.")
    note: str = Field(default="", description=_NOTE)
    value: float
    state: State = Field(default="existing", description=_STATE)


class GrowthScene(_Model):
    """A limit, size, speed, or price changes. Columns with the exact numbers of the sources, old
    before new. Claims that the amounts can be compared one to one."""

    kind: Literal["growth"]
    unit: str = Field(description="Unit of every value, for example TiB, IOPS or days.")
    amounts: list[Amount] = Field(description="Two to four quantities.")
    limit: Limit = ""


class Route(_Model):
    """One way from the start to the destination."""

    name: str = Field(description="What distinguishes this way, a few words.")
    note: str = Field(default="", description=_NOTE)
    through: list[Thing] = Field(
        description="What it passes on the way, in order. At most two, or three when there is "
        "only one route. May be empty."
    )
    state: State = Field(default="existing", description=_STATE + " A limited way is closed.")


class RouteScene(_Model):
    """Traffic, a request, data, or an identity gets from a start to a destination: through a
    gateway, a private endpoint, a check. Show the old and the new way, or an open and a closed
    one, side by side. A way that nobody mentions must not be implied: name the ones that stay."""

    kind: Literal["route"]
    start: Thing
    destination: Thing
    routes: list[Route] = Field(description="One to three ways.")
    limit: Limit = ""


class SplitScene(_Model):
    """One stream is divided among several targets, or each request goes to one of them."""

    kind: Literal["split"]
    source: Thing
    rule: str = Field(description="What decides which target gets a request.")
    division: Literal["existing", "new"] = Field(
        default="existing",
        description="new: that the stream is divided is what the change brings, even when the "
        "targets were there before. existing: it was divided before, and a target is added or lost.",
    )
    targets: list[Thing] = Field(
        description="Two to five targets. Their state tells whether they themselves are new."
    )
    limit: Limit = ""


class CopyScene(_Model):
    """The same data or workload also exists in another place: replica, backup, zone, region."""

    kind: Literal["copy"]
    original: Thing
    copies: list[Thing] = Field(
        description="As many as the sources speak of, four at most; the note says where they are. "
        "Copies that do not differ get the same name and note, which are then written once."
    )
    how: str = Field(description="How the copy gets there, for example 'asynchronous'.")
    failure: str = Field(
        default="",
        description="What happens when the original fails. Empty unless the update is about that.",
    )
    limit: Limit = ""


class FilterScene(_Model):
    """Something inspects what passes and holds back a part of it: a firewall, a guardrail, a
    validation. gate is the filter, and its note says what it looks at. Claims that the held back
    part does not arrive."""

    kind: Literal["filter"]
    gate: Thing
    passes: str = Field(description="What gets through.")
    stopped: str = Field(description="What is held back.")
    unchecked: str = Field(
        default="", description="What goes past the filter without being inspected, or empty."
    )
    limit: Limit = ""


class SwapScene(_Model):
    """The frame stays, its content is exchanged: a rule whose addresses are updated, a platform
    whose key or library is replaced."""

    kind: Literal["swap"]
    stays: str = Field(description="What stays as it is, one to four words.")
    holds: Literal["one", "several"] = Field(
        default="several",
        description="one: the frame has a single such part, for example its key or its zone. "
        "several: a list, for example the addresses in a rule, whose entries are exchanged.",
    )
    incoming: Thing
    outgoing: Thing
    by: str = Field(description="Who or what makes the exchange, and when.")
    limit: Limit = ""


class InsightScene(_Model):
    """Something becomes visible that was hidden so far: metrics, logs, findings. subject is what
    one looks into."""

    kind: Literal["insight"]
    subject: Thing
    visible: list[Entry] = Field(description="Two to four things that can be seen.")
    hidden: str = Field(default="", description="What still cannot be seen there, or empty.")
    limit: Limit = ""


class LayersScene(_Model):
    """Something consists of layers and one of them changes: runtime, host, isolation, who is
    responsible for what."""

    kind: Literal["layers"]
    layers: list[Entry] = Field(description="Three to five layers, the uppermost first.")
    limit: Limit = ""


class FitScene(_Model):
    """A platform now accepts something else: a protocol, a version, a data source, a tool. The
    ones it accepted before are already plugged in, a limited one does not fit."""

    kind: Literal["fit"]
    platform: str = Field(description="What it is plugged into, one to four words.")
    parts: list[Thing] = Field(
        description="Two to four parts of one kind, for example all of them protocols or all of "
        "them services: what it accepted before, at least one new part, and perhaps one that does "
        "not fit."
    )
    limit: Limit = ""


class Period(_Model):
    """How long something is kept."""

    name: str = Field(description="Which setting, tier or phase, or 'until now'.")
    note: str = Field(
        default="", description="A condition, or what is possible in this phase. A few words."
    )
    value: float = Field(description="Length of the period.")
    state: State = Field(default="existing", description=_STATE)


class RetentionScene(_Model):
    """Something is kept or protected for a time: backups, deleted items, logs, snapshots that
    nobody can delete."""

    kind: Literal["retention"]
    event: str = Field(description="When the time starts, for example 'deleted'.")
    unit: str = Field(description="Unit of the periods, for example days.")
    order: Literal["alternatives", "consecutive"] = Field(
        default="alternatives",
        description="alternatives: every period starts with the event, such as the old and the "
        "new one. consecutive: phases, each of which starts when the one before ends.",
    )
    periods: list[Period] = Field(
        description="One or two alternatives, the old one first, or two or three phases."
    )
    during: str = Field(description="What is possible, or prevented, during the whole time.")
    ends_with: Literal["gone", "unprotected"] = Field(
        default="gone",
        description="gone: it no longer exists afterwards. unprotected: it still exists, but the "
        "period no longer protects it.",
    )
    after: str = Field(description="What is the case afterwards.")
    limit: Limit = ""


class DatedEvent(_Model):
    """One day in a series."""

    date: str = Field(description=_DATE)
    name: str = Field(description="What happens, a few words.")
    note: str = Field(default="", description=_NOTE)
    state: State = Field(default="existing", description=_STATE)


class DatesScene(_Model):
    """Several dates that count, in order. For a single end of support use the end scene."""

    kind: Literal["dates"]
    events: list[DatedEvent] = Field(description="Two to five events, the earliest first.")
    limit: Limit = ""


Scene = Union[
    EndScene,
    GrowthScene,
    RouteScene,
    SplitScene,
    CopyScene,
    FilterScene,
    SwapScene,
    InsightScene,
    LayersScene,
    FitScene,
    RetentionScene,
    DatesScene,
]

# List fields and how many entries a picture has room for.
_COUNTS = {
    "amounts": (2, 4),
    "routes": (1, 3),
    "targets": (2, 5),
    "copies": (1, 4),
    "visible": (2, 4),
    "layers": (3, 5),
    "parts": (2, 4),
    "periods": (1, 3),
    "events": (2, 5),
}


def parse_date(value: str) -> Optional[date]:
    """Read ``YYYY-MM-DD`` or ``YYYY-MM``; a month counts from its first day."""
    match = _ISO_DATE.fullmatch(value.strip())
    if match is None:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3] or 1))
    except ValueError:
        return None


def structure_problems(scene: Scene) -> list[str]:
    """What has to be corrected before the scene can be drawn at all."""
    problems = []
    shown = {word for label in words(scene)[:-1] for word in label.split()}
    if scene.limit and set(scene.limit.split()) <= shown:
        problems.append("limit repeats the labels; say something else or leave it empty.")
    for name, (least, most) in _COUNTS.items():
        entries = getattr(scene, name, None)
        if entries is not None and not least <= len(entries) <= most:
            problems.append(f"{name} needs {least} to {most} entries, not {len(entries)}.")
    for value in dates(scene):
        if parse_date(value) is None:
            problems.append(f"'{value}' is not a date in the form YYYY-MM-DD or YYYY-MM.")
    if isinstance(scene, EndScene) and not scene.end_date:
        problems.append("end_date is empty; choose another scene when no date is known.")
    if isinstance(scene, EndScene) and scene.successor_until and not scene.successor:
        problems.append("successor_until needs a successor.")
    if isinstance(scene, RouteScene):
        most = 3 if len(scene.routes) == 1 else 2
        if any(len(route.through) > most for route in scene.routes):
            problems.append(f"a route can pass at most {most} objects here.")
    if isinstance(scene, (GrowthScene, RetentionScene)):
        values = scene.amounts if isinstance(scene, GrowthScene) else scene.periods
        if any(entry.value <= 0 for entry in values):
            problems.append("every value has to be above zero.")
        if len(scene.unit) > LONGEST_UNIT:
            problems.append("unit names only the unit, such as TiB or %; explain it in a note.")
    if isinstance(scene, RetentionScene):
        fitting = (2, 3) if scene.order == "consecutive" else (1, 2)
        if len(scene.periods) not in fitting:
            problems.append(f"{scene.order} periods are {fitting[0]} or {fitting[1]}.")
    if isinstance(scene, DatesScene):
        days = [parse_date(event.date) for event in scene.events]
        known = [day for day in days if day]
        if known != sorted(known):
            problems.append("events have to be in the order of their dates.")
    if not _shows_change(scene):
        problems.append("nothing is marked as new or limited, so the picture shows no change.")
    return problems


def _shows_change(scene: Scene) -> bool:
    if isinstance(scene, (EndScene, SwapScene)):
        return True
    if isinstance(scene, SplitScene) and scene.division == "new":
        return True
    return bool(_states(scene) & {"new", "limited"})


def _states(value: Any) -> set[str]:
    """Every state that occurs in a scene."""
    if isinstance(value, BaseModel):
        found = {value.state} if hasattr(value, "state") else set()
        return found.union(*(_states(getattr(value, name)) for name in type(value).model_fields))
    if isinstance(value, list):
        return set().union(*map(_states, value))
    return set()


def dates(scene: Scene) -> list[str]:
    """Dates that are fields of the scene, as they were written."""
    found: list[str] = []
    if isinstance(scene, EndScene):
        found = [scene.end_date, scene.successor_until]
    elif isinstance(scene, DatesScene):
        found = [event.date for event in scene.events]
    return [value for value in found if value]


def words(scene: Scene) -> list[str]:
    """Every text a reader sees in the picture, in a fixed order."""
    found: list[str] = []

    def note(text: str) -> str:
        found.append(text)
        return text

    map_words(scene.model_dump(), note)
    return found


def map_words(value: Any, change: Callable[[str], str], name: str = "") -> Any:
    """Copy dumped data and change every text in it that a reader sees, in a fixed order."""
    if isinstance(value, dict):
        return {key: map_words(item, change, key) for key, item in value.items()}
    if isinstance(value, list):
        return [map_words(item, change, name) for item in value]
    if isinstance(value, str) and value and name not in _NOT_WORDS:
        return change(value)
    return value
