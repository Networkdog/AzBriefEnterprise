"""Shared domain models for Azure Update analysis results and plans.

Kept separate from ``src.agent.analyzer`` so control-plane runtimes (FastAPI web app,
WebJob scheduler, Archive, Email) never import ``langgraph``, ``langchain_core``, or
the Hosted Agent tool layer.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, PrivateAttr

from src.agent.resource_evidence import ResourceQueryEvidence


class RelevanceStatus(str, Enum):
    """Update relevance status."""

    RELEVANT = "relevant"
    NOT_RELEVANT = "not_relevant"
    OPPORTUNITY = "opportunity"
    UNKNOWN = "unknown"


class UrgencyLevel(str, Enum):
    """Update urgency level."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ActionItem(BaseModel):
    """Actionable recommendation with safety-verification metadata."""

    step: int = 1
    priority: int = 1
    urgency: str = "medium"
    task: str
    why: str = ""
    target_resources: list[str] = []
    procedure: str = ""
    cli_command: str = ""
    estimated_time: str = ""
    deadline: str = ""
    risk_if_not_done: str = ""
    precaution: str = ""
    rollback: str = ""
    reference_url: str = ""
    verification_status: str = ""
    verification_notes: list[str] = []


class ImpactSummary(BaseModel):
    """Structured impact summary."""

    cost_impact: str = ""
    security_impact: str = ""
    performance_impact: str = ""
    operational_impact: str = ""


class AnalysisResult(BaseModel):
    """Result of Azure Update analysis."""

    update_id: str
    update_title: str
    update_category: str = "new_feature"
    urgency: UrgencyLevel = UrgencyLevel.MEDIUM
    importance: str = ""
    impact_level: str = ""
    job_relevance: str = ""
    blast_radius_score: int = 0
    blast_radius_detail: str = ""
    relevance: RelevanceStatus
    one_line_summary: str = ""
    relevance_evidence: str = ""
    relevance_reason: str
    affected_resources: list[dict[str, Any]]
    resource_queries: list[ResourceQueryEvidence] = Field(default_factory=list)
    impact_summary: str
    impact_details: Optional[ImpactSummary] = None
    action_items: list[ActionItem] = []
    recommendations: list[str]
    reference_docs: list[dict[str, str]]
    visual_assets: list[dict[str, str]] = Field(default_factory=list)
    additional_checks: list[str] = []
    should_notify: bool
    _evidence_resource_summary: str = PrivateAttr(default="")
    _evidence_task_results: dict[str, str] = PrivateAttr(default_factory=dict)
    _evidence_update_context: str = PrivateAttr(default="")
    _hosted_trace_id: str = PrivateAttr(default="")


class AnalysisTask(BaseModel):
    """Individual task in the analysis plan."""

    task_id: str
    description: str
    method: Literal[
        "kql",
        "cost_api",
        "billing_api",
        "learn_search",
        "advisor",
        "service_health",
        "resource_health",
        "policy",
        "azure_rest",
        "context",
    ]
    tool_name: str
    tool_args: dict[str, Any]
    purpose: str
    status: Literal["pending", "running", "completed", "failed", "skipped"] = "pending"
    result: Optional[str] = None
    error: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 3


class AnalysisPlan(BaseModel):
    """Full analysis plan."""

    plan_id: str
    update_summary: str
    analysis_goal: str
    tasks: list[AnalysisTask]
    plan_revision: int = 0
    max_plan_revisions: int = 2


class EvaluationResult(BaseModel):
    """Evaluation of analysis results."""

    verdict: Literal["sufficient", "partial", "insufficient", "model_error"]
    coverage: dict[str, bool]
    missing_aspects: list[str]
    suggestions: list[str]
    reason: str


_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_NUMERIC_DATE_RE = re.compile(r"(?<!\d)(\d{4})[./](\d{1,2})[./](\d{1,2})(?!\d)")
_LOCALIZED_DATE_RE = re.compile(
    r"(?<!\d)(\d{4})\s*(?:년|年)\s*(\d{1,2})\s*(?:월|月)\s*(\d{1,2})\s*(?:일|日)"
)
_ENGLISH_DATE_RE = re.compile(
    r"\b("
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?"
    r")\s+(\d{1,2}),\s+(\d{4})\b",
    re.IGNORECASE,
)
_ISO_MONTH_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})(?!-\d|\d)")
_MONTH_NUMBERS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def parse_retirement_date(value: Any) -> Optional[datetime]:
    """Extract a UTC retirement date from free-form deadline text."""
    if not isinstance(value, str) or not value.strip():
        return None

    def _utc(year: str | int, month: str | int, day: str | int) -> Optional[datetime]:
        try:
            return datetime(int(year), int(month), int(day), tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return None

    for pattern in (_ISO_DATE_RE, _NUMERIC_DATE_RE, _LOCALIZED_DATE_RE):
        match = pattern.search(value)
        if match:
            parsed = _utc(*match.groups())
            if parsed is not None:
                return parsed

    english_match = _ENGLISH_DATE_RE.search(value)
    if english_match:
        month_name, day, year = english_match.groups()
        parsed = _utc(year, _MONTH_NUMBERS[month_name[:3].lower()], day)
        if parsed is not None:
            return parsed

    month_match = _ISO_MONTH_RE.search(value)
    if month_match:
        return _utc(month_match.group(1), month_match.group(2), 1)

    return None


def extract_retirement_countdowns(
    items: list[dict[str, Any]],
    *,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """Build sorted D-day countdown rows directly from analyzed digest items."""
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    countdowns: list[dict[str, Any]] = []

    for entry in items:
        result = entry.get("result")
        if result is None or entry.get("skip_reason"):
            continue
        if getattr(result, "update_category", "") != "retirement":
            continue
        if getattr(result, "relevance", None) != RelevanceStatus.RELEVANT:
            continue

        parsed_date: Optional[datetime] = None
        for action in getattr(result, "action_items", []) or []:
            parsed_date = parse_retirement_date(getattr(action, "deadline", ""))
            if parsed_date is not None:
                break
        if parsed_date is None:
            parsed_date = parse_retirement_date(getattr(result, "one_line_summary", ""))

        days_remaining = (parsed_date.date() - today).days if parsed_date is not None else None
        countdowns.append(
            {
                "update_id": result.update_id,
                "title": result.update_title,
                "retirement_date": parsed_date.strftime("%Y-%m-%d") if parsed_date else "",
                "days_remaining": days_remaining,
                "affected_resource_count": len(getattr(result, "affected_resources", []) or []),
            }
        )

    def _sort_key(row: dict[str, Any]) -> tuple[int, int]:
        days = row["days_remaining"]
        if days is None:
            return (2, 0)
        if days < 0:
            return (0, days)
        return (1, days)

    return sorted(countdowns, key=_sort_key)
