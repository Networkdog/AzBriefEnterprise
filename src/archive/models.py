"""Versioned contracts of the report archive."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.agent.models import UpdateReport

ARCHIVE_SCHEMA_VERSION = "2"
ARCHIVE_ID_PATTERN = r"^[0-9]{13}-[0-9a-f]{32}$"


class ArchiveSource(str, Enum):
    """Control-plane entry point that produced an archived analysis."""

    SCHEDULED_DIGEST = "scheduled_digest"
    ADMIN_RUN = "admin_run"
    API_ANALYZE = "api_analyze"
    # 아래 경로는 더 이상 쓰지 않지만 이미 저장된 문서를 읽기 위해 남긴다.
    API_ORCHESTRATE = "api_orchestrate"
    API_BATCH = "api_batch"
    MCP = "mcp"


class ArchivedUpdate(BaseModel):
    """The announcement a report explains, as it was published."""

    id: str
    title: str
    description: str = ""
    link: str = ""
    published_date: Optional[datetime] = None
    categories: list[str] = Field(default_factory=list)
    azure_services: list[str] = Field(default_factory=list)
    update_type: Optional[str] = None
    status: Optional[str] = None


class ArchiveDocument(BaseModel):
    """Immutable report stored as one archive object."""

    schema_version: Literal["2"] = ARCHIVE_SCHEMA_VERSION
    archive_id: str = Field(pattern=ARCHIVE_ID_PATTERN)
    analyzed_at: datetime
    source: ArchiveSource
    run_id: str = Field(default="", max_length=128)
    update: ArchivedUpdate
    report: UpdateReport

    @field_validator("analyzed_at")
    @classmethod
    def normalize_analyzed_at(cls, value: datetime) -> datetime:
        """Store every archive timestamp as timezone-aware UTC."""
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_update_identity(self) -> "ArchiveDocument":
        """Reject a document that pairs a report with a different update."""
        if self.report.update_id != self.update.id:
            raise ValueError("report.update_id must match update.id")
        return self


def parse_archive_document(payload: bytes | str) -> ArchiveDocument:
    """Read a stored document of any schema version.

    Raises:
        ValueError: The payload is not a known archive document.
    """
    data = json.loads(payload)
    if isinstance(data, dict) and data.get("schema_version") == "1":
        data = _upgrade_v1(data)
    return ArchiveDocument.model_validate(data)


def _upgrade_v1(data: dict[str, Any]) -> dict[str, Any]:
    """Show a report of the former format in the current one; the stored object is untouched."""
    old = data["result"]
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in old.get("affected_resources") or []:
        groups.setdefault(row.get("reason") or "-", []).append(
            {
                "name": row["name"],
                "type": row.get("type", ""),
                "resource_group": row.get("resourceGroup", ""),
                "subscription_id": row.get("subscriptionId") or row.get("subscription", ""),
                "subscription_name": row.get("subscriptionName", ""),
                "location": row.get("location", ""),
            }
        )
    impact_groups = []
    for number, (reason, resources) in enumerate(groups.items(), start=1):
        counts = Counter(row["subscription_id"] for row in resources if row["subscription_id"])
        names = {row["subscription_id"]: row["subscription_name"] for row in resources}
        impact_groups.append(
            {
                "id": f"G{number}",
                "label": reason,
                "resource_count": len(resources),
                "subscription_count": len(counts),
                "subscriptions": [
                    {"id": key, "name": names[key] or key, "resources": count}
                    for key, count in counts.most_common()
                ],
                "resources": resources,
            }
        )
    levels = {"critical": "high", "high": "high", "medium": "medium", "low": "low"}
    fallback = levels.get(str(old.get("urgency")), "medium")
    references = [
        {
            "title": item["title"],
            "url": item.get("url", ""),
            "note": item.get("related_content") or item.get("description", ""),
        }
        for item in old.get("reference_docs") or []
    ]
    actions = [
        {
            "task": item["task"],
            "why": item.get("why", ""),
            "deadline": item.get("deadline", ""),
            "targets": item.get("target_resources") or [],
            "steps": [item["procedure"]] if item.get("procedure") else [],
            "command": item.get("cli_command", ""),
            "caution": item.get("precaution", ""),
            "rollback": item.get("rollback", ""),
            "reference_url": item.get("reference_url", ""),
            "command_withheld": item.get("verification_status") == "blocked",
        }
        for item in old.get("action_items") or []
    ]
    return {
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "archive_id": data["archive_id"],
        "analyzed_at": data["analyzed_at"],
        "source": data["source"],
        "run_id": data.get("run_id", ""),
        "update": data["update"],
        "report": {
            "update_id": old["update_id"],
            "update_title": old["update_title"],
            "language": data.get("report_language", "ko"),
            "headline": old["update_title"],
            "summary": old.get("one_line_summary") or old["update_title"],
            "category": old.get("update_category", "new_feature"),
            "importance": old.get("importance") or fallback,
            "impact_level": old.get("impact_level") or fallback,
            "relevance": old["relevance"],
            "body": "\n\n".join([_v1_narrative(old), *_v1_impact(old)]),
            "environment": old.get("relevance_evidence", ""),
            "impact_groups": impact_groups,
            "actions": actions,
            "open_questions": old.get("additional_checks") or [],
            "references": references,
            "trace_id": data.get("trace_id", ""),
        },
    }


def _v1_narrative(old: dict[str, Any]) -> str:
    """Former reports numbered every paragraph with ``1.``; show them as paragraphs."""
    text = str(old.get("relevance_reason") or "")
    if len(re.findall(r"(?m)^1\. ", text)) > 1 and not re.search(r"(?m)^2\. ", text):
        text = re.sub(r"(?m)^1\. ", "", text)
    return text


def _v1_impact(old: dict[str, Any]) -> list[str]:
    """Impact texts, which some former reports stored as JSON inside the summary."""
    details = old.get("impact_details")
    summary = str(old.get("impact_summary") or "")
    if not details:
        try:
            details = json.loads(summary)
        except ValueError:
            details = {"impact": summary}
    values = details.values() if isinstance(details, dict) else [summary]
    return [text.strip() for text in values if isinstance(text, str) and text.strip()]


class ArchiveSummary(BaseModel):
    """Bounded list-view projection of an archive document."""

    model_config = ConfigDict(extra="forbid")

    archive_id: str = Field(pattern=ARCHIVE_ID_PATTERN)
    analyzed_at: datetime
    source: ArchiveSource
    run_id: str = ""
    update_id: str
    title: str
    headline: str = ""
    published_date: Optional[datetime] = None
    azure_services: list[str] = Field(default_factory=list)
    update_category: str = ""
    importance: str = ""
    impact_level: str = ""
    relevance: str = ""
    one_line_summary: str = ""
    affected_resource_count: int = 0
    action_item_count: int = 0

    @classmethod
    def from_document(cls, document: ArchiveDocument) -> "ArchiveSummary":
        """Build the stable list projection from a validated document."""
        report = document.report
        return cls(
            archive_id=document.archive_id,
            analyzed_at=document.analyzed_at,
            source=document.source,
            run_id=document.run_id,
            update_id=document.update.id,
            title=document.update.title,
            headline=report.headline,
            published_date=document.update.published_date,
            azure_services=document.update.azure_services,
            update_category=report.category,
            importance=report.importance,
            impact_level=report.impact_level,
            relevance=report.relevance.value,
            one_line_summary=report.summary,
            affected_resource_count=report.resource_count,
            action_item_count=len(report.actions),
        )


class ArchiveReceipt(BaseModel):
    """Result of committing one immutable archive document."""

    model_config = ConfigDict(extra="forbid")

    archived: bool
    archive_id: str = ""
    object_name: str = ""


class ArchiveQuery(BaseModel):
    """Validated filters for a bounded archive listing."""

    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=200)
    service: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=100)
    relevance: str = Field(default="", max_length=50)
    importance: str = Field(default="", max_length=50)
    impact_level: str = Field(default="", max_length=50)
    source: Optional[ArchiveSource] = None
    update_id: str = Field(default="", max_length=2_000)
    analyzed_after: Optional[datetime] = None
    analyzed_before: Optional[datetime] = None
    published_after: Optional[datetime] = None
    published_before: Optional[datetime] = None
    limit: int = Field(default=25, ge=1, le=50)
    cursor: str = Field(default="", max_length=512)

    @field_validator(
        "analyzed_after",
        "analyzed_before",
        "published_after",
        "published_before",
    )
    @classmethod
    def normalize_query_datetime(cls, value: Optional[datetime]) -> Optional[datetime]:
        """Normalize every filter boundary to timezone-aware UTC."""
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_ranges(self) -> "ArchiveQuery":
        """Reject inverted date ranges before they reach a storage scan."""
        ranges = (
            (self.analyzed_after, self.analyzed_before, "analyzed"),
            (self.published_after, self.published_before, "published"),
        )
        for lower, upper, name in ranges:
            if lower and upper and lower > upper:
                raise ValueError(f"{name}_after must not be later than {name}_before")
        return self


class ArchivePage(BaseModel):
    """Cursor-paginated archive summaries."""

    model_config = ConfigDict(extra="forbid")

    items: list[ArchiveSummary] = Field(default_factory=list)
    next_cursor: str = ""
    scanned: int = 0
    has_more: bool = False
