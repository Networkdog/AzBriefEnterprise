"""Orchestrated digest control-plane runs.

A triggered WebJob (or an admin pressing "run now") drives RSS selection,
checkpointing, and delivery here. Each update is delegated through the analyzer
interface to the Foundry Hosted Agent; this module never owns the LangGraph runtime.

The checkpoint is durable and lives in :mod:`src.services.checkpoint`. A run
resolves its start point from it and commits back only the watermark covering
the contiguous prefix of finished updates, so an interrupted run can never make
the next one skip an unanalysed update.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from structlog import get_logger
from structlog.contextvars import bind_contextvars, reset_contextvars

from src.admin.configuration import get_admin_configuration
from src.agent.scope import AnalysisScope
from src.config import get_settings
from src.error_logging import redact_text
from src.i18n.labels import get_labels
from src.services.checkpoint import get_checkpoint_store

logger = get_logger()

MAX_TRACKED_RUNS = 50
MAX_CONSECUTIVE_FAILURES = 3
MAX_RUN_ISSUES = 50
_ISSUE_MESSAGE_CHARS = 500
_ISSUE_TITLE_CHARS = 200
_ISSUE_FIELD_CHARS = 120

RunIssueStage = Literal[
    "selection",
    "analysis",
    "deferred",
    "halted",
    "archive",
    "digest",
    "delivery",
    "checkpoint",
    "run",
]


@dataclass(frozen=True)
class RunSelection:
    """Validated target selector for an orchestrated run."""

    mode: Literal["checkpoint", "date_range", "recent", "update_id", "update_url"] = "checkpoint"
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    recent_count: Optional[int] = None
    update_id: str = ""
    update_url: str = ""

    def __post_init__(self) -> None:
        if self.mode == "date_range":
            if self.start_date is None or self.end_date is None:
                raise ValueError("date_range requires start_date and end_date")
            if _ensure_utc(self.start_date) > _ensure_utc(self.end_date):
                raise ValueError("start_date must not be later than end_date")
        elif self.mode == "recent":
            if self.recent_count is None or self.recent_count < 1:
                raise ValueError("recent_count must be at least 1")
        elif self.mode == "update_id":
            if not self.update_id.isdigit():
                raise ValueError("update_id must contain digits only")
        elif self.mode == "update_url":
            parsed = urlparse(self.update_url)
            hostname = (parsed.hostname or "").lower()
            if (
                parsed.scheme != "https"
                or hostname != "azure.microsoft.com"
                or "updates" not in {part.lower() for part in parsed.path.split("/") if part}
            ):
                raise ValueError("update_url must be an HTTPS Azure Updates URL")

    def to_dict(self) -> dict[str, Any]:
        """Serialize the selector without exposing any sensitive value."""

        def iso(value: Optional[datetime]) -> Optional[str]:
            return _ensure_utc(value).isoformat() if value else None

        return {
            "mode": self.mode,
            "start_date": iso(self.start_date),
            "end_date": iso(self.end_date),
            "recent_count": self.recent_count,
            "update_id": self.update_id or None,
            "update_url": self.update_url or None,
        }


def _ensure_utc(value: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _filter_updates(updates: list, since: datetime) -> list:
    """Return updates published after ``since``, in chronological order."""
    fallback = datetime.min.replace(tzinfo=timezone.utc)
    selected = [u for u in updates if u.published_date and _ensure_utc(u.published_date) > since]
    return sorted(selected, key=lambda u: _ensure_utc(u.published_date or fallback))


def _chronological(updates: list) -> list:
    """Return dated updates oldest-first, followed by undated single targets."""
    fallback = datetime.max.replace(tzinfo=timezone.utc)
    return sorted(updates, key=lambda item: _ensure_utc(item.published_date or fallback))


async def _select_targets(record: "RunRecord", rss_parser: Any) -> list:
    """Resolve one run selector through the parser's owning lookup method."""
    selection = record.selection
    if selection.mode == "checkpoint":
        since = await resolve_since(record.since, record)
        record.since = since
        return _filter_updates(await rss_parser.get_updates(), since)

    if selection.mode == "date_range":
        updates = await rss_parser.get_updates_by_date_range(
            selection.start_date,
            selection.end_date,
        )
    elif selection.mode == "recent":
        updates = sorted(
            await rss_parser.get_updates(),
            key=lambda item: (
                _ensure_utc(item.published_date)
                if item.published_date
                else datetime.min.replace(tzinfo=timezone.utc)
            ),
            reverse=True,
        )[: selection.recent_count]
    elif selection.mode == "update_id":
        update = await rss_parser.fetch_update_by_id(selection.update_id)
        updates = [update] if update else []
    else:
        update = await rss_parser.get_update_by_url(selection.update_url)
        if update is None:
            details = await rss_parser.fetch_update_details(selection.update_url)
            update = details.get("update")
            if update is None and (details.get("title") or details.get("content")):
                from src.rss.parser import AzureUpdate

                update = AzureUpdate(
                    id=selection.update_url,
                    title=details.get("title") or "Unknown Update",
                    description=details.get("content") or "",
                    link=selection.update_url,
                    published_date=None,
                    categories=[],
                    azure_services=[],
                    update_type=None,
                    status=None,
                )
        updates = [update] if update else []

    if not updates:
        raise ValueError(f"No Azure Updates matched selector '{selection.mode}'")
    return _chronological(updates)


class _WatermarkCursor:
    """Tracks the newest timestamp that is safe to report as processed.

    Updates are chronological but finish out of order under concurrency, so the
    newest finished update is not a safe watermark — everything behind it that
    is still running would be skipped forever. Only an unbroken prefix counts.
    """

    def __init__(self, targets: list):
        self._targets = targets
        self._finished: set[int] = set()
        self.cursor = 0
        self.watermark: Optional[datetime] = None

    def finish(self, index: int) -> None:
        """Mark target ``index`` (0-based) done and advance the prefix."""
        self._finished.add(index)
        advanced = False
        while self.cursor < len(self._targets) and self.cursor in self._finished:
            self.cursor += 1
            advanced = True
        if not advanced:
            return
        published = self._targets[self.cursor - 1].published_date
        if published is None:
            return
        candidate = _ensure_utc(published)
        if self.watermark is None or candidate > self.watermark:
            self.watermark = candidate

    @property
    def pending(self) -> int:
        return len(self._targets) - self.cursor


@dataclass
class RunRecord:
    """State of a single orchestrated digest run."""

    run_id: str
    source: str = "scheduled_digest"
    status: str = "queued"  # queued | running | completed | partial | failed
    since: Optional[datetime] = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: Optional[datetime] = None
    watermark: Optional[datetime] = None
    total: int = 0
    analyzed: int = 0
    archived: int = 0
    archive_failed: int = 0
    failed: int = 0
    relevant: int = 0
    deferred: int = 0
    pending: int = 0
    email_sent: bool = False
    send_email: bool = True
    dry_run: bool = False
    selection: RunSelection = field(default_factory=RunSelection)
    commit_checkpoint: bool = True
    checkpoint_committed: bool = False
    error: str = ""
    issues: list[dict[str, Any]] = field(default_factory=list)
    issues_dropped: int = 0

    def add_issue(
        self,
        stage: RunIssueStage,
        message: str,
        *,
        update_id: str = "",
        update_title: str = "",
        error_type: str = "",
        status_code: Optional[int] = None,
        trace_id: str = "",
        request_id: str = "",
        week_range: str = "",
    ) -> None:
        """Record one redacted, bounded diagnostic for the Admin run detail.

        Issues explain *why* a run ended ``partial`` or ``failed``. They carry
        only operational identifiers (public update IDs/titles, trace and
        request IDs, status codes) and never subscriber addresses or report
        content. The list is capped so a run over hundreds of failing updates
        cannot grow the in-memory run store without bound.
        """
        if len(self.issues) >= MAX_RUN_ISSUES:
            self.issues_dropped += 1
            return

        def bounded(value: Any, limit: int = _ISSUE_FIELD_CHARS) -> str:
            return redact_text(str(value or "")).strip()[:limit]

        self.issues.append(
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "stage": stage,
                "message": bounded(message, _ISSUE_MESSAGE_CHARS) or "Unknown error",
                "update_id": bounded(update_id),
                "update_title": bounded(update_title, _ISSUE_TITLE_CHARS),
                "error_type": bounded(error_type),
                "status_code": status_code if isinstance(status_code, int) else None,
                "trace_id": bounded(trace_id),
                "request_id": bounded(request_id),
                "week_range": bounded(week_range),
            }
        )

    def add_exception_issue(
        self,
        stage: RunIssueStage,
        exc: BaseException,
        *,
        update: Any = None,
        week_range: str = "",
        prefix: str = "",
    ) -> None:
        """Record an exception with the identifiers it carries (trace/status/request)."""
        detail = str(exc).strip() or type(exc).__name__
        self.add_issue(
            stage,
            f"{prefix}{detail}" if prefix else detail,
            update_id=getattr(update, "id", "") if update is not None else "",
            update_title=getattr(update, "title", "") if update is not None else "",
            error_type=type(exc).__name__,
            status_code=getattr(exc, "status_code", None),
            trace_id=getattr(exc, "trace_id", "") or "",
            request_id=getattr(exc, "request_id", "") or "",
            week_range=week_range,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize for the API. Contains no secrets."""

        def iso(value: Optional[datetime]) -> Optional[str]:
            return value.isoformat() if value else None

        elapsed = (self.finished_at or datetime.now(timezone.utc)) - self.started_at
        return {
            "run_id": self.run_id,
            "source": self.source,
            "status": self.status,
            "since": iso(self.since),
            "started_at": iso(self.started_at),
            "finished_at": iso(self.finished_at),
            "watermark": iso(self.watermark),
            "total": self.total,
            "analyzed": self.analyzed,
            "archived": self.archived,
            "archive_failed": self.archive_failed,
            "failed": self.failed,
            "relevant": self.relevant,
            "deferred": self.deferred,
            "pending": self.pending,
            "email_sent": self.email_sent,
            "send_email": self.send_email,
            "dry_run": self.dry_run,
            "selection": self.selection.to_dict(),
            "commit_checkpoint": self.commit_checkpoint,
            "checkpoint_committed": self.checkpoint_committed,
            "elapsed_seconds": round(elapsed.total_seconds(), 1),
            "error": redact_text(self.error),
            "issues": [
                {
                    key: (redact_text(value) if isinstance(value, str) else value)
                    for key, value in issue.items()
                }
                for issue in self.issues
            ],
            "issues_dropped": self.issues_dropped,
        }


def _issue_summary(issue: dict[str, Any]) -> str:
    """Render one issue as a short single-line hint for ``RunRecord.error``."""
    subject = issue.get("update_id") or issue.get("week_range") or ""
    prefix = f"[{issue.get('stage', 'run')}] " + (f"{subject}: " if subject else "")
    return (prefix + str(issue.get("message", "")))[:240]


class RunStore:
    """Bounded in-memory registry of recent runs.

    Deliberately not durable: the checkpoint lives elsewhere, so losing a run
    record only means a poller stops seeing it. The next run re-covers whatever
    window the checkpoint still points at — duplicate work, never a skipped
    update.
    """

    def __init__(self, max_runs: int = MAX_TRACKED_RUNS):
        self._runs: OrderedDict[str, RunRecord] = OrderedDict()
        self._max_runs = max_runs

    def create(
        self,
        since: Optional[datetime],
        dry_run: bool = False,
        selection: Optional[RunSelection] = None,
        commit_checkpoint: bool = True,
        send_email: bool = True,
    ) -> RunRecord:
        record = RunRecord(
            run_id=uuid.uuid4().hex,
            since=since,
            dry_run=dry_run,
            selection=selection or RunSelection(),
            commit_checkpoint=commit_checkpoint,
            send_email=send_email,
        )
        self._runs[record.run_id] = record
        while len(self._runs) > self._max_runs:
            self._runs.popitem(last=False)
        return record

    def get(self, run_id: str) -> Optional[RunRecord]:
        return self._runs.get(run_id)

    def recent(self, limit: int = 10) -> list[RunRecord]:
        return list(reversed(list(self._runs.values())))[:limit]

    @property
    def active_count(self) -> int:
        return sum(1 for r in self._runs.values() if r.status in ("queued", "running"))


_run_store = RunStore()

# Strong references to in-flight tasks; asyncio only holds weak ones.
_active_tasks: set[asyncio.Task] = set()

# Runtime services registered by the FastAPI lifespan handler.
_services: dict[str, Any] = {}


def get_run_store() -> RunStore:
    """Return the process-wide run registry."""
    return _run_store


def register_services(
    analyzer: Any,
    email_service: Any,
    rss_parser: Any,
    archive_service: Any = None,
) -> None:
    """Register the long-lived services an orchestrated run needs."""
    _services["analyzer"] = analyzer
    _services["email_service"] = email_service
    _services["rss_parser"] = rss_parser
    _services["archive_service"] = archive_service


def services_ready() -> bool:
    """True once the application lifespan has registered its services."""
    return bool(_services.get("analyzer") and _services.get("rss_parser"))


def start_run(
    since: Optional[datetime] = None,
    dry_run: bool = False,
    source: str = "api_orchestrate",
    selection: Optional[RunSelection] = None,
    commit_checkpoint: bool = True,
    send_email: bool = True,
) -> RunRecord:
    """Create a run record and drive it in the background.

    Args:
        since: Only analyse updates published after this instant. Defaults to
            the last 24 hours when the caller has no checkpoint.
        dry_run: Collect targets without analysing or sending email.
        send_email: Deliver a digest after analysis. Disable for an archive-only run.

    Returns:
        The newly created record, already queued.

    Raises:
        RuntimeError: When the application services are not registered yet.
    """
    if not services_ready():
        raise RuntimeError("Orchestrator services are not initialized")

    record = _run_store.create(
        since=since,
        dry_run=dry_run,
        selection=selection,
        commit_checkpoint=commit_checkpoint,
        send_email=send_email,
    )
    record.source = source
    task = asyncio.create_task(
        execute_run(
            record,
            _services["analyzer"],
            _services.get("email_service"),
            _services["rss_parser"],
            _services.get("archive_service"),
        )
    )
    _active_tasks.add(task)
    task.add_done_callback(_active_tasks.discard)
    logger.info(
        "orchestrator_run_started",
        run_id=record.run_id,
        since=since.isoformat() if since else None,
        selection=record.selection.mode,
        send_email=record.send_email,
        dry_run=dry_run,
    )
    return record


def default_since() -> datetime:
    """Fallback window when neither the caller nor the checkpoint has a value."""
    return datetime.now(timezone.utc) - timedelta(hours=24)


async def resolve_since(
    explicit: Optional[datetime], record: Optional["RunRecord"] = None
) -> datetime:
    """Decide where a run starts: the caller's value, the checkpoint, or 24h ago.

    Args:
        explicit: Instant supplied by the caller, or None to resume.
        record: Optional run record that receives a diagnostic when the
            checkpoint cannot be read.

    Returns:
        An aware UTC datetime.
    """
    if explicit is not None:
        return _ensure_utc(explicit)
    try:
        stored = await get_checkpoint_store().get()
    except Exception as exc:
        logger.warning("checkpoint_read_failed", error=str(exc))
        if record is not None:
            record.add_exception_issue(
                "checkpoint",
                exc,
                prefix="Checkpoint read failed; fell back to the last 24 hours: ",
            )
        stored = None
    return stored or default_since()


async def _commit_checkpoint(record: RunRecord) -> None:
    """Advance the durable checkpoint. Never raises — not advancing is safe."""
    if record.watermark is None or record.dry_run or not record.commit_checkpoint:
        return
    store = get_checkpoint_store()
    try:
        record.checkpoint_committed = await store.advance(record.watermark)
    except Exception as exc:
        logger.warning("checkpoint_commit_failed", run_id=record.run_id, error=str(exc))
        record.add_exception_issue(
            "checkpoint",
            exc,
            prefix="Checkpoint commit failed; the next run re-covers this window: ",
        )
        return
    if record.checkpoint_committed:
        logger.info(
            "checkpoint_committed",
            run_id=record.run_id,
            watermark=record.watermark.isoformat(),
        )
        return
    if not getattr(store, "configured", False):
        logger.info(
            "checkpoint_not_advanced",
            run_id=record.run_id,
            reason="store_not_configured",
            watermark=record.watermark.isoformat(),
        )
        return
    try:
        current = await store.get()
    except Exception:
        current = None
    if current is not None and current >= record.watermark:
        logger.info(
            "checkpoint_not_advanced",
            run_id=record.run_id,
            reason="already_at_or_after",
            watermark=record.watermark.isoformat(),
            stored=current.isoformat(),
        )
        return
    logger.warning(
        "checkpoint_not_advanced",
        run_id=record.run_id,
        reason="write_not_applied",
        watermark=record.watermark.isoformat(),
    )
    record.add_issue(
        "checkpoint",
        "Checkpoint was not advanced to "
        f"{record.watermark.isoformat()} (concurrent writers kept winning); "
        "the next run re-covers this window.",
    )


def parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 instant into aware UTC.

    Args:
        value: Timestamp string, optionally ending in ``Z``. Empty means None.

    Returns:
        An aware UTC datetime, or None when no value was supplied.

    Raises:
        ValueError: When the string is not a valid ISO-8601 timestamp.
    """
    if not value:
        return None
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def execute_run(
    record: RunRecord,
    analyzer: Any,
    email_service: Any,
    rss_parser: Any,
    archive_service: Any = None,
) -> RunRecord:
    """Analyse every update since ``record.since`` and send the digest.

    Failures on a single update are isolated; the wall-clock budget defers the
    remainder to the next run instead of truncating an analysis mid-flight.

    Args:
        record: Run record to update in place.
        analyzer: Hosted Agent analyzer proxy (or a compatible test double).
        email_service: ``EmailService`` instance.
        rss_parser: ``AzureUpdateParser`` instance.

    Returns:
        The same record, completed or failed.
    """
    from src.agent.resilience import RunDeadline

    settings = get_settings()
    record.status = "running"
    started = time.time()
    failure_recorded = False
    context_tokens = bind_contextvars(run_id=record.run_id)
    try:
        try:
            targets = await _select_targets(record, rss_parser)
        except Exception as exc:
            record.add_exception_issue(
                "selection",
                exc,
                prefix=f"Target selection ({record.selection.mode}) failed: ",
            )
            failure_recorded = True
            raise
        record.total = len(targets)
        logger.info(
            "orchestrator_targets_selected",
            run_id=record.run_id,
            source=record.source,
            selection=record.selection.mode,
            total=len(targets),
            since=record.since.isoformat() if record.since else None,
            dry_run=record.dry_run,
            send_email=record.send_email,
            max_concurrency=settings.max_concurrent_analyses,
            time_budget_s=settings.run_time_budget_s,
        )

        if not targets:
            record.status = "completed"
            record.finished_at = datetime.now(timezone.utc)
            logger.info(
                "orchestrator_run_empty",
                run_id=record.run_id,
                since=record.since.isoformat() if record.since else None,
            )
            return record

        cursor = _WatermarkCursor(targets)
        deadline = RunDeadline(budget_s=settings.run_time_budget_s)
        semaphore = asyncio.Semaphore(settings.max_concurrent_analyses)
        results_lock = asyncio.Lock()
        analysis_finished = asyncio.Condition(results_lock)
        digest_items: list[dict] = []
        archive_errors: list[str] = []
        active_analyses = 0
        consecutive_failures = 0
        halted_after_failures = 0
        slowest_s = 0.0

        async def _analyze_one(index: int, update) -> None:
            nonlocal active_analyses, consecutive_failures, halted_after_failures, slowest_s
            async with semaphore:
                async with analysis_finished:
                    while consecutive_failures >= MAX_CONSECUTIVE_FAILURES and active_analyses:
                        await analysis_finished.wait()
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        halted_after_failures = consecutive_failures
                        return
                    if not deadline.has_budget_for(slowest_s):
                        record.deferred += 1
                        logger.info(
                            "orchestrator_update_deferred",
                            run_id=record.run_id,
                            update_id=getattr(update, "id", ""),
                            reason="run_time_budget",
                            estimate_s=round(slowest_s, 1),
                        )
                        return
                    active_analyses += 1

                update_id = getattr(update, "id", "")
                logger.info(
                    "orchestrator_update_started",
                    run_id=record.run_id,
                    update_id=update_id,
                    position=index + 1,
                    total=len(targets),
                )
                update_started = time.time()
                try:
                    result = await analyzer.analyze_update(update)
                except Exception as exc:
                    logger.warning(
                        "orchestrator_update_failed",
                        run_id=record.run_id,
                        update_id=update_id,
                        trace_id=getattr(exc, "trace_id", ""),
                        request_id=getattr(exc, "request_id", ""),
                        error=str(exc),
                        error_type=type(exc).__name__,
                        status_code=getattr(exc, "status_code", None),
                        elapsed_s=round(time.time() - update_started, 1),
                    )
                    async with results_lock:
                        record.failed += 1
                        consecutive_failures += 1
                        record.add_exception_issue("analysis", exc, update=update)
                        # A permanently broken update must not pin the watermark.
                        cursor.finish(index)
                    return
                else:
                    async with results_lock:
                        record.analyzed += 1
                        consecutive_failures = 0
                        if result.should_notify:
                            record.relevant += 1
                    logger.info(
                        "orchestrator_update_analyzed",
                        run_id=record.run_id,
                        update_id=update_id,
                        trace_id=getattr(result, "_hosted_trace_id", "") or "",
                        should_notify=bool(getattr(result, "should_notify", False)),
                        elapsed_s=round(time.time() - update_started, 1),
                    )
                finally:
                    async with analysis_finished:
                        active_analyses -= 1
                        analysis_finished.notify_all()

                receipt = None
                if archive_service is not None:
                    try:
                        from src.archive.models import ArchiveSource

                        receipt = await archive_service.archive_analysis(
                            update,
                            result,
                            ArchiveSource(record.source),
                            run_id=record.run_id,
                        )
                        if archive_service.configured and not receipt.archived:
                            raise RuntimeError("configured archive did not persist the analysis")
                    except Exception as exc:
                        logger.error(
                            "orchestrator_archive_failed",
                            run_id=record.run_id,
                            update_id=update_id,
                            error=str(exc),
                            error_type=type(exc).__name__,
                            status_code=getattr(exc, "status_code", None),
                        )
                        async with results_lock:
                            record.archive_failed += 1
                            archive_errors.append(str(exc)[:200])
                            record.add_exception_issue(
                                "archive",
                                exc,
                                update=update,
                                prefix="Archive write failed; delivery and checkpoint were "
                                "withheld: ",
                            )
                        return
                    if receipt is not None and receipt.archived:
                        logger.info(
                            "orchestrator_update_archived",
                            run_id=record.run_id,
                            update_id=update_id,
                            archive_id=receipt.archive_id,
                        )

                async with results_lock:
                    if receipt is not None and receipt.archived:
                        record.archived += 1
                    digest_items.append(
                        {
                            "update": update,
                            "result": result,
                            "skip_reason": "",
                            "archive_id": receipt.archive_id if receipt else "",
                            "archive_url": (
                                archive_service.detail_url(receipt.archive_id)
                                if receipt and receipt.archived
                                else ""
                            ),
                        }
                    )
                    slowest_s = max(slowest_s, time.time() - update_started)
                    cursor.finish(index)

        if record.dry_run:
            record.deferred = len(targets)
        else:
            await asyncio.gather(*[_analyze_one(i, update) for i, update in enumerate(targets)])
            if halted_after_failures:
                logger.warning(
                    "orchestrator_analysis_halted",
                    run_id=record.run_id,
                    reason="consecutive_analysis_failures",
                    consecutive_failures=halted_after_failures,
                    failure_threshold=MAX_CONSECUTIVE_FAILURES,
                    analyzed=record.analyzed,
                    failed=record.failed,
                    pending=cursor.pending,
                    deferred=record.deferred,
                )
                record.add_issue(
                    "halted",
                    f"Analysis stopped after {halted_after_failures} consecutive failures; "
                    f"{cursor.pending} target(s) were not run. Check the analysis issues "
                    "above and the Hosted Agent health before re-running.",
                )
            if record.deferred:
                record.add_issue(
                    "deferred",
                    f"{record.deferred} update(s) were deferred because the run time budget "
                    f"(RUN_TIME_BUDGET_S={settings.run_time_budget_s}) could not fit another "
                    "analysis; the next run picks them up.",
                )
            if archive_errors:
                record.watermark = cursor.watermark
                record.pending = cursor.pending
                failure_recorded = True
                raise RuntimeError(
                    f"Archive persistence failed for {len(archive_errors)} analysis result(s)"
                )
            if record.send_email:
                if email_service is None:
                    record.add_issue(
                        "digest",
                        "Email delivery was requested but no email service is available.",
                    )
                elif not digest_items:
                    record.add_issue(
                        "digest",
                        "Email delivery was requested but no update was analyzed successfully, "
                        "so there was nothing to send.",
                    )
                record.email_sent = await _send_digest(
                    digest_items,
                    analyzer,
                    email_service,
                    deadline=deadline,
                    estimate_s=max(slowest_s, 1.0),
                    run_id=record.run_id,
                    record=record,
                )

        record.watermark = cursor.watermark
        record.pending = cursor.pending
        await _commit_checkpoint(record)
        record.status = "completed"
        if not record.dry_run:
            problems = []
            if record.failed or record.pending or record.deferred:
                problems.append(
                    f"Analysis incomplete: {record.analyzed} analyzed, {record.failed} failed, "
                    f"{record.pending} pending, {record.deferred} deferred"
                )
            if halted_after_failures:
                problems.append(
                    "Analysis stopped after consecutive failures; pending targets were not run"
                )
            if record.send_email and not record.email_sent:
                problems.append("One or more weekly digests were not delivered")
            if problems:
                record.status = "partial"
                first = _issue_summary(record.issues[0]) if record.issues else ""
                record.error = "; ".join(problems) + (f"; first issue: {first}" if first else "")
        record.finished_at = datetime.now(timezone.utc)
        logger.info(
            "orchestrator_run_complete",
            run_id=record.run_id,
            error=record.error,
            elapsed_s=round(time.time() - started, 1),
            issue_count=len(record.issues) + record.issues_dropped,
            **{
                k: v
                for k, v in record.to_dict().items()
                if k
                in (
                    "total",
                    "analyzed",
                    "failed",
                    "relevant",
                    "deferred",
                    "pending",
                    "status",
                    "email_sent",
                )
            },
        )
    except Exception as exc:
        record.status = "failed"
        record.error = str(exc)[:300]
        record.finished_at = datetime.now(timezone.utc)
        if not failure_recorded:
            record.add_exception_issue("run", exc)
        logger.error(
            "orchestrator_run_failed",
            run_id=record.run_id,
            error=str(exc),
            error_type=type(exc).__name__,
            issue_count=len(record.issues) + record.issues_dropped,
            elapsed_s=round(time.time() - started, 1),
        )
    finally:
        reset_contextvars(**context_tokens)

    return record


async def _send_digest(
    digest_items: list[dict],
    analyzer: Any,
    email_service: Any,
    deadline: Any = None,
    estimate_s: float = 0.0,
    *,
    run_id: str = "",
    record: Optional[RunRecord] = None,
) -> bool:
    """Send one digest per UTC Monday-Sunday release week and recipient in this run."""
    if not digest_items or email_service is None:
        logger.info(
            "orchestrator_digest_skipped",
            run_id=run_id,
            reason="no_items" if not digest_items else "no_email_service",
        )
        return False

    weekly_items: dict[str, list[dict]] = {}
    for item in sorted(
        digest_items,
        key=lambda item: (
            _ensure_utc(item["update"].published_date)
            if item["update"].published_date
            else datetime.max.replace(tzinfo=timezone.utc)
        ),
    ):
        published = item["update"].published_date
        if published:
            release_date = _ensure_utc(published).date()
            week_start = release_date - timedelta(days=release_date.weekday())
            week_end = week_start + timedelta(days=6)
            week_range = f"{week_start.isoformat()} ~ {week_end.isoformat()}"
        else:
            week_range = "N/A"
        weekly_items.setdefault(week_range, []).append(item)

    logger.info(
        "orchestrator_digest_started",
        run_id=run_id,
        update_count=len(digest_items),
        week_count=len(weekly_items),
    )
    deliveries: list[bool] = []
    for week_range, items in sorted(weekly_items.items()):
        delivered = await _send_digest_for_period(
            items,
            analyzer,
            email_service,
            date_range=week_range,
            deadline=deadline,
            estimate_s=estimate_s,
            run_id=run_id,
            record=record,
        )
        deliveries.append(delivered)
        logger.info(
            "orchestrator_weekly_digest_complete",
            run_id=run_id,
            week_range=week_range,
            update_count=len(items),
            delivered=delivered,
            status="completed" if delivered else "failed",
        )
    return all(deliveries)


async def _send_digest_for_period(
    digest_items: list[dict],
    analyzer: Any,
    email_service: Any,
    *,
    date_range: str,
    deadline: Any = None,
    estimate_s: float = 0.0,
    run_id: str = "",
    record: Optional[RunRecord] = None,
) -> bool:
    """Customize and deliver one release week's digest to each recipient."""
    subscribers = await get_admin_configuration().get_subscribers()

    def _issue(stage: RunIssueStage, message: str, **fields: Any) -> None:
        if record is not None:
            record.add_issue(stage, message, week_range=date_range, **fields)

    def _delivery_failure(recipient_label: str) -> None:
        detail = getattr(email_service, "last_delivery_error", None) or {}
        reason = str(detail.get("message") or "the mail transport reported no delivery")
        logger.warning(
            "orchestrator_recipient_not_delivered",
            run_id=run_id,
            week_range=date_range,
            recipient=recipient_label,
            error_type=detail.get("error_type", ""),
            status_code=detail.get("status_code"),
            error=reason,
        )
        _issue(
            "delivery",
            f"Digest for {recipient_label} was not delivered: {reason}",
            error_type=str(detail.get("error_type") or ""),
            status_code=detail.get("status_code"),
        )

    try:
        if not subscribers:
            sent = bool(await email_service.send_digest_report(digest_items, date_range=date_range))
            if not sent:
                _delivery_failure("the default recipient")
            return sent

        def _scope_key(scope: AnalysisScope) -> tuple[tuple[str, ...], ...]:
            return (
                tuple(sorted(value.casefold() for value in scope.management_groups)),
                tuple(sorted(value.casefold() for value in scope.subscriptions)),
                tuple(sorted(value.casefold() for value in scope.resource_groups)),
            )

        subscriber_scopes = {
            subscriber.email: AnalysisScope.from_subscriber(subscriber)
            for subscriber in subscribers
        }
        unique_scopes: dict[tuple[tuple[str, ...], ...], AnalysisScope] = {}
        for scope in subscriber_scopes.values():
            if scope.is_bounded:
                unique_scopes.setdefault(_scope_key(scope), scope)

        scoped_results: dict[tuple[tuple[tuple[str, ...], ...], int], Any] = {}
        if unique_scopes:
            semaphore = asyncio.Semaphore(get_settings().max_concurrent_analyses)

            async def _analyze_scoped(item: dict, scope: AnalysisScope) -> Any:
                async with semaphore:
                    if deadline is not None and not deadline.has_budget_for(max(estimate_s, 1.0)):
                        raise RuntimeError("run deadline cannot fit another scoped analysis")
                    return await analyzer.analyze_update(item["update"], scope=scope)

            jobs = [
                (scope_key, index, _analyze_scoped(item, scope))
                for scope_key, scope in unique_scopes.items()
                for index, item in enumerate(digest_items)
                if item.get("result")
            ]
            outcomes = await asyncio.gather(
                *(job[2] for job in jobs),
                return_exceptions=True,
            )
            for (scope_key, index, _), outcome in zip(jobs, outcomes):
                scoped_results[(scope_key, index)] = outcome
            scope_numbers = {key: number for number, key in enumerate(unique_scopes, start=1)}
            for (scope_key, index, _), outcome in zip(jobs, outcomes):
                if isinstance(outcome, BaseException):
                    update = digest_items[index]["update"]
                    if record is not None:
                        record.add_exception_issue(
                            "digest",
                            outcome,
                            update=update,
                            week_range=date_range,
                            prefix=(
                                f"Scoped analysis for subscriber scope #{scope_numbers[scope_key]} "
                                "failed; affected recipients get a skip notice for this update: "
                            ),
                        )

        async def _customize_and_send(recipient_index: int, subscriber) -> bool:
            recipient_label = f"recipient #{recipient_index}"
            scope = subscriber_scopes[subscriber.email]
            labels = get_labels(subscriber.language)
            with_results: list[tuple[int, dict, Any]] = []
            items_by_index: dict[int, dict] = {}
            for index, item in enumerate(digest_items):
                if not item.get("result"):
                    items_by_index[index] = item
                    continue
                source_result = item["result"]
                if scope.is_bounded:
                    source_result = scoped_results.get((_scope_key(scope), index))
                    if isinstance(source_result, BaseException) or source_result is None:
                        logger.warning(
                            "subscriber_scoped_analysis_failed",
                            run_id=run_id,
                            recipient=recipient_label,
                            update_id=getattr(item["update"], "id", ""),
                            error=(
                                type(source_result).__name__
                                if isinstance(source_result, BaseException)
                                else "missing_result"
                            ),
                            exc_info=(
                                source_result if isinstance(source_result, BaseException) else False
                            ),
                        )
                        items_by_index[index] = {
                            **item,
                            "result": None,
                            "skip_reason": labels["subscriber_scope_analysis_failed"],
                            "archive_id": "",
                            "archive_url": "",
                            "subscriber_scope_bounded": True,
                        }
                        continue
                with_results.append((index, item, source_result))

            customized = await asyncio.gather(
                *[
                    analyzer.customize_for_subscriber(source_result, subscriber, item["update"])
                    for _, item, source_result in with_results
                ],
                return_exceptions=True,
            )
            for (index, item, source_result), result in zip(with_results, customized):
                if isinstance(result, BaseException):
                    logger.warning(
                        "subscriber_customization_failed",
                        run_id=run_id,
                        recipient=recipient_label,
                        update_id=getattr(item["update"], "id", ""),
                        exc_info=result,
                    )
                    if record is not None:
                        record.add_exception_issue(
                            "digest",
                            result,
                            update=item["update"],
                            week_range=date_range,
                            prefix=(
                                f"Customization for {recipient_label} failed; the canonical "
                                "report was sent instead: "
                            ),
                        )
                    items_by_index[index] = {
                        **item,
                        "result": source_result,
                        "archive_id": "" if scope.is_bounded else item.get("archive_id", ""),
                        "archive_url": "" if scope.is_bounded else item.get("archive_url", ""),
                        "subscriber_scope_bounded": scope.is_bounded,
                    }
                else:
                    items_by_index[index] = {
                        **item,
                        "result": result,
                        "archive_id": "" if scope.is_bounded else item.get("archive_id", ""),
                        "archive_url": "" if scope.is_bounded else item.get("archive_url", ""),
                        "subscriber_scope_bounded": scope.is_bounded,
                    }
            items = [items_by_index[index] for index in range(len(digest_items))]
            sent = bool(
                await email_service.send_digest_report(
                    items,
                    date_range=date_range,
                    recipient=subscriber.email,
                    language=subscriber.language,
                )
            )
            if not sent:
                _delivery_failure(recipient_label)
            return sent

        outcomes = await asyncio.gather(
            *[
                _customize_and_send(number, sub)
                for number, sub in enumerate(subscribers, start=1)
            ],
            return_exceptions=True,
        )
        delivered = sum(1 for outcome in outcomes if outcome is True)
        for number, outcome in enumerate(outcomes, start=1):
            if isinstance(outcome, BaseException):
                logger.warning(
                    "orchestrator_recipient_delivery_failed",
                    run_id=run_id,
                    week_range=date_range,
                    recipient=f"recipient #{number}",
                    exc_info=outcome,
                )
                if record is not None:
                    record.add_exception_issue(
                        "delivery",
                        outcome,
                        week_range=date_range,
                        prefix=f"Digest for recipient #{number} failed: ",
                    )
        if delivered < len(subscribers):
            logger.warning(
                "orchestrator_digest_partial",
                run_id=run_id,
                week_range=date_range,
                delivered=delivered,
                total=len(subscribers),
            )
        return delivered == len(subscribers)
    except Exception as exc:
        logger.warning(
            "orchestrator_digest_failed",
            run_id=run_id,
            week_range=date_range,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        if record is not None:
            record.add_exception_issue(
                "digest", exc, week_range=date_range, prefix="Digest delivery failed: "
            )
        return False
