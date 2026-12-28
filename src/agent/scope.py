"""Resource boundary of a reader, bound to the current async context for queries."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_RESOURCE_GROUP_ID_RE = re.compile(
    r"^/?subscriptions/(?P<subscription>[^/]+)/resourcegroups/(?P<group>[^/]+)(?:/.*)?$",
    re.IGNORECASE,
)


def _normalize_subscription_id(value: Any) -> str:
    text = str(value).strip().strip("/")
    if text.casefold().startswith("subscriptions/"):
        text = text.split("/", 2)[1]
    try:
        return str(UUID(text))
    except ValueError as exc:
        raise ValueError(f"Invalid Azure Subscription ID: {text!r}") from exc


def _resource_group_id_parts(value: Any) -> tuple[str, str] | None:
    match = _RESOURCE_GROUP_ID_RE.fullmatch(str(value).strip())
    if match is None:
        return None
    return _normalize_subscription_id(match.group("subscription")), match.group("group")


class AnalysisScope(BaseModel):
    """Hard resource boundary applied to every Resource Graph query."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    management_groups: tuple[str, ...] = Field(default_factory=tuple, max_length=100)
    subscriptions: tuple[str, ...] = Field(default_factory=tuple, max_length=100)
    resource_groups: tuple[str, ...] = Field(default_factory=tuple, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def preserve_resource_group_parent_subscriptions(cls, value: Any) -> Any:
        """Derive and validate parent subscriptions from full Resource Group IDs."""
        if not isinstance(value, dict):
            return value
        data = dict(value)
        raw_groups = data.get("resource_groups")
        if raw_groups is None or isinstance(raw_groups, (str, bytes)):
            return data

        parents = {
            parts[0] for item in raw_groups if (parts := _resource_group_id_parts(item)) is not None
        }
        if not parents:
            return data

        raw_subscriptions = data.get("subscriptions")
        if not raw_subscriptions:
            data["subscriptions"] = sorted(parents)
            return data
        if isinstance(raw_subscriptions, (str, bytes)):
            return data

        explicit = {_normalize_subscription_id(item) for item in raw_subscriptions}
        missing = parents - explicit
        if missing:
            raise ValueError(
                "Resource Group ARM ID parent subscriptions are outside the explicit "
                f"subscription scope: {', '.join(sorted(missing))}"
            )
        return data

    @field_validator("management_groups", "subscriptions", "resource_groups", mode="before")
    @classmethod
    def normalize_values(cls, value: Any, info) -> tuple[str, ...]:
        """Normalize full ARM IDs and de-duplicate scope values case-insensitively."""
        field_name = info.field_name
        if isinstance(value, (str, bytes)):
            raise ValueError(f"{field_name} must be an array, not a scalar string")
        normalized: list[str] = []
        seen: set[str] = set()
        for item in value or ():
            raw_text = str(item).strip()
            text = raw_text.strip("/")
            lowered = text.casefold()
            if field_name == "management_groups":
                marker = "providers/microsoft.management/managementgroups/"
                if marker in lowered:
                    text = text[lowered.index(marker) + len(marker) :].split("/", 1)[0]
            elif field_name == "subscriptions":
                text = _normalize_subscription_id(raw_text)
            elif field_name == "resource_groups" and "/" in text:
                parts = _resource_group_id_parts(raw_text)
                if parts is None:
                    raise ValueError(f"Invalid Azure Resource Group ID: {raw_text!r}")
                parent_subscription, group_name = parts
                text = f"/subscriptions/{parent_subscription}/resourceGroups/{group_name}"
            if not text:
                raise ValueError(f"{field_name} cannot contain an empty value")
            if field_name == "management_groups":
                valid = (
                    len(text) <= 90
                    and text[0].isalnum()
                    and not text.endswith(".")
                    and all(
                        character.isascii() and (character.isalnum() or character in "-_.()")
                        for character in text
                    )
                )
                if not valid:
                    raise ValueError(f"Invalid Azure Management Group ID: {text!r}")
            elif field_name == "resource_groups":
                group_name = (
                    _resource_group_id_parts(text)[1]
                    if _resource_group_id_parts(text) is not None
                    else text
                )
                valid = (
                    len(group_name) <= 90
                    and not group_name.endswith(".")
                    and all(character.isalnum() or character in "-_.()" for character in group_name)
                )
                if not valid:
                    raise ValueError(f"Invalid Azure Resource Group name: {group_name!r}")
            key = text.casefold()
            if text and key not in seen:
                seen.add(key)
                normalized.append(text)
        return tuple(normalized)

    @classmethod
    def from_subscriber(cls, subscriber: Any) -> "AnalysisScope":
        """Build a scope from a Subscriber-compatible object."""
        return cls(
            management_groups=getattr(subscriber, "management_groups", ()),
            subscriptions=getattr(subscriber, "subscriptions", ()),
            resource_groups=getattr(subscriber, "resource_groups", ()),
        )

    @property
    def is_bounded(self) -> bool:
        """Return whether at least one resource boundary is configured."""
        return bool(self.management_groups or self.subscriptions or self.resource_groups)


_CURRENT_ANALYSIS_SCOPE: ContextVar[AnalysisScope] = ContextVar(
    "azbrief_analysis_scope",
    default=AnalysisScope(),
)


@contextmanager
def analysis_scope_context(scope: AnalysisScope | None) -> Iterator[AnalysisScope]:
    """Bind one resource scope without leaking it into concurrent work."""
    effective = scope or AnalysisScope()
    token = _CURRENT_ANALYSIS_SCOPE.set(effective)
    try:
        yield effective
    finally:
        _CURRENT_ANALYSIS_SCOPE.reset(token)


def current_analysis_scope() -> AnalysisScope:
    """Return the resource scope bound to the current async context."""
    return _CURRENT_ANALYSIS_SCOPE.get()
