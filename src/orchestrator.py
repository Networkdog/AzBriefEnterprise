"""Digest runs: select updates, explain them, deliver the digests, advance the checkpoint.

The triggered WebJob and the Admin console both start runs here. The checkpoint is durable and
lives in :mod:`src.services.checkpoint`; a run resolves its start point from it and commits
back only the time up to which every update has been handled.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from structlog import get_logger
from structlog.contextvars import bind_contextvars, reset_contextvars

from src.agent.analyzer import UpdateAnalyzer
from src.archive.models import ArchiveReceipt, ArchiveSource
from src.archive.service import ArchiveService
from src.config import get_settings
from src.delivery import deliver_digest
from src.email.digest import DigestItem
from src.email.service import EmailService
from src.error_logging import redact_text
from src.rss.parser import AzureUpdate, AzureUpdateParser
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
        return _filter_updates(await rss_parser.get_updates_since(since), since)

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
        updates = [await rss_parser.find_update(selection.update_url)]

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
        self._published = [
            _ensure_utc(update.published_date) if update.published_date else None
            for update in targets
        ]
        self._finished: set[int] = set()
        self.cursor = 0

    def finish(self, index: int) -> None:
        """Mark target ``index`` (0-based) done and advance the prefix."""
        self._finished.add(index)
        while self.cursor in self._finished:
            self.cursor += 1

    @property
    def watermark(self) -> Optional[datetime]:
        """Time before the first open update.

        The next run selects what was published after it, and many announcements share their time.
        """
        first_open = self._published[self.cursor] if self.pending else None
        done = [published for published in self._published[: self.cursor] if published]
        return max((time for time in done if not first_open or time < first_open), default=None)

    @property
    def pending(self) -> int:
        return len(self._published) - self.cursor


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

        def bounded(value: Any, limit: int = _ISSUE_FIELD_CHARS) -> str:
            return redact_text(str(value or "")).strip()[:limit]

        issue = {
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
        logger.warning("run_issue", **issue)
        if len(self.issues) >= MAX_RUN_ISSUES:
            self.issues_dropped += 1
        else:
            self.issues.append(issue)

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

    The first scheduled run stores its start. Without it, a window in which nothing was
    published or nothing could be explained would be lost when the next run starts more than
    24 hours later.

    Args:
        explicit: Instant supplied by the caller, or None to resume.
        record: Optional run record that receives a diagnostic when the
            checkpoint cannot be read or created.

    Returns:
        An aware UTC datetime.
    """
    if explicit is not None:
        return _ensure_utc(explicit)
    store = get_checkpoint_store()
    try:
        stored = await store.get()
    except Exception as exc:
        logger.warning("checkpoint_read_failed", error=str(exc))
        if record is not None:
            # Moving the checkpoint would skip what lies between it and these 24 hours.
            record.commit_checkpoint = False
            record.add_exception_issue(
                "checkpoint",
                exc,
                prefix="Checkpoint read failed; this run covers the last 24 hours and does not move it: ",
            )
        return default_since()
    if stored is not None:
        return stored
    since = default_since()
    if record is not None and record.commit_checkpoint and not record.dry_run:
        try:
            await store.advance(since)
        except Exception as exc:
            logger.warning("checkpoint_commit_failed", run_id=record.run_id, error=str(exc))
            record.add_exception_issue(
                "checkpoint",
                exc,
                prefix="Checkpoint could not be created; the next run starts 24 hours back: ",
            )
    return since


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


class ArchiveWriteError(RuntimeError):
    """A finished report could not be stored; delivery and checkpoint must wait."""


async def explain_update(
    update: AzureUpdate,
    *,
    analyzer: UpdateAnalyzer,
    archive_service: Optional[ArchiveService],
    source: ArchiveSource,
    run_id: str = "",
) -> tuple[DigestItem, ArchiveReceipt]:
    """Analyze one update and store the report before anything is delivered.

    Raises:
        ArchiveWriteError: A configured archive did not accept the report.
    """
    report = await analyzer.analyze_update(update)
    if archive_service is None or not archive_service.configured:
        return DigestItem(update, report), ArchiveReceipt(archived=False)
    try:
        receipt = await archive_service.archive_report(update, report, source, run_id)
        if not receipt.archived:
            raise RuntimeError("the store reported no write")
    except Exception as exc:
        raise ArchiveWriteError(f"Archive write failed: {exc}") from exc
    url = archive_service.detail_url(receipt.archive_id)
    return DigestItem(update, report, archive_url=url), receipt


class _AnalysisPass:
    """Explains the targets of one run with a fixed number of workers."""

    def __init__(
        self,
        record: RunRecord,
        targets: list[AzureUpdate],
        analyzer: UpdateAnalyzer,
        archive_service: Optional[ArchiveService],
    ):
        settings = get_settings()
        self._record = record
        self._analyzer = analyzer
        self._archive = archive_service
        self._workers = min(settings.max_concurrent_analyses, len(targets))
        self._budget_s = settings.run_time_budget_s
        self._started = time.monotonic()
        self._queue = deque(enumerate(targets))
        self._cursor = _WatermarkCursor(targets)
        self._failed: list[tuple[int, AzureUpdate]] = []
        self._consecutive_failures = 0
        self._slowest_s = 0.0
        self._items: dict[int, DigestItem] = {}

    async def run(self) -> list[DigestItem]:
        """Work through the queue and return one digest item per handled update."""
        await asyncio.gather(*(self._work() for _ in range(self._workers)))
        if self._queue:
            # 연속 실패는 대개 일시적인 장애이므로 실패한 업데이트도 다음 실행에서 다시 분석한다.
            self._record.add_issue(
                "halted",
                f"Analysis stopped after {self._consecutive_failures} consecutive failures; "
                f"{len(self._queue)} update(s) were not started. The next run retries them.",
            )
        else:
            for index, update in self._failed:
                self._cursor.finish(index)
                self._items[index] = DigestItem(update)
        self._record.watermark = self._cursor.watermark
        self._record.pending = self._cursor.pending
        return [self._items[index] for index in sorted(self._items)]

    async def _work(self) -> None:
        while self._queue and self._consecutive_failures < MAX_CONSECUTIVE_FAILURES:
            elapsed = time.monotonic() - self._started
            if self._budget_s and elapsed + self._slowest_s > self._budget_s:
                self._record.deferred = len(self._queue)
                self._record.add_issue(
                    "deferred",
                    f"{len(self._queue)} update(s) were deferred because the run time budget "
                    f"(RUN_TIME_BUDGET_S={self._budget_s}) could not fit another analysis; the "
                    "next run picks them up.",
                )
                self._queue.clear()
                return
            await self._explain(*self._queue.popleft())

    async def _explain(self, index: int, update: AzureUpdate) -> None:
        record = self._record
        started = time.monotonic()
        try:
            item, receipt = await explain_update(
                update,
                analyzer=self._analyzer,
                archive_service=self._archive,
                source=ArchiveSource(record.source),
                run_id=record.run_id,
            )
        except ArchiveWriteError as exc:
            record.analyzed += 1
            record.archive_failed += 1
            record.add_exception_issue("archive", exc, update=update)
            # 저장하지 못하면 실행 전체가 실패하므로 남은 분석에 비용을 쓰지 않는다.
            self._queue.clear()
            return
        except Exception as exc:
            record.failed += 1
            self._consecutive_failures += 1
            self._failed.append((index, update))
            record.add_exception_issue("analysis", exc, update=update)
            return
        self._consecutive_failures = 0
        self._slowest_s = max(self._slowest_s, time.monotonic() - started)
        record.analyzed += 1
        record.archived += int(receipt.archived)
        record.relevant += int(item.report is not None and item.report.applies)
        self._items[index] = item
        self._cursor.finish(index)


async def execute_run(
    record: RunRecord,
    analyzer: UpdateAnalyzer,
    email_service: Optional[EmailService],
    rss_parser: AzureUpdateParser,
    archive_service: Optional[ArchiveService] = None,
) -> RunRecord:
    """Explain the selected updates, deliver the digests, and advance the checkpoint.

    A failing update does not stop the others. The checkpoint moves only over updates that were
    explained or failed on their own, so an interrupted run never makes the next one skip any.

    Returns:
        The same record, completed, partial, or failed.
    """
    record.status = "running"
    started = time.monotonic()
    context_tokens = bind_contextvars(run_id=record.run_id)
    try:
        try:
            targets = await _select_targets(record, rss_parser)
        except Exception as exc:
            record.add_exception_issue(
                "selection", exc, prefix=f"Target selection ({record.selection.mode}) failed: "
            )
            raise
        record.total = len(targets)
        logger.info(
            "orchestrator_targets_selected",
            source=record.source,
            selection=record.selection.mode,
            total=len(targets),
            since=record.since.isoformat() if record.since else None,
            dry_run=record.dry_run,
            send_email=record.send_email,
        )
        if record.dry_run:
            record.deferred = len(targets)
        elif targets:
            items = await _AnalysisPass(record, targets, analyzer, archive_service).run()
            if record.archive_failed:
                raise ArchiveWriteError(
                    f"{record.archive_failed} report(s) could not be archived; nothing was "
                    "delivered and the checkpoint was not advanced"
                )
            if record.send_email:
                record.email_sent = await _send_digests(record, items, analyzer, email_service)
            await _commit_checkpoint(record)
        _conclude(record)
    except Exception as exc:
        record.status = "failed"
        record.error = redact_text(str(exc))[:300]
        if not record.issues:
            record.add_exception_issue("run", exc)
    finally:
        record.finished_at = datetime.now(timezone.utc)
        failed = record.status == "failed"
        shown = "status error total analyzed failed relevant deferred pending email_sent"
        (logger.error if failed else logger.info)(
            "orchestrator_run_failed" if failed else "orchestrator_run_complete",
            elapsed_s=round(time.monotonic() - started, 1),
            issue_count=len(record.issues) + record.issues_dropped,
            **{name: getattr(record, name) for name in shown.split()},
        )
        reset_contextvars(**context_tokens)
    return record


def _conclude(record: RunRecord) -> None:
    """Set the final status of a run that reached its end."""
    problems = []
    if not record.dry_run and (record.failed or record.pending or record.deferred):
        problems.append(
            f"Analysis incomplete: {record.analyzed} analyzed, {record.failed} failed, "
            f"{record.pending} pending, {record.deferred} deferred"
        )
    if record.total and record.send_email and not record.dry_run and not record.email_sent:
        problems.append("One or more digests were not delivered")
    record.status = "partial" if problems else "completed"
    if problems and record.issues:
        problems.append(f"first issue: {_issue_summary(record.issues[0])}")
    record.error = "; ".join(problems)


def _week_of(update: AzureUpdate) -> str:
    """Monday-to-Sunday week of publication in UTC; empty for an undated update."""
    if update.published_date is None:
        return ""
    day = _ensure_utc(update.published_date).date()
    monday = day - timedelta(days=day.weekday())
    return f"{monday.isoformat()} ~ {(monday + timedelta(days=6)).isoformat()}"


async def _send_digests(
    record: RunRecord,
    items: list[DigestItem],
    analyzer: UpdateAnalyzer,
    email_service: Optional[EmailService],
) -> bool:
    """Send one digest per publication week, oldest week first."""
    if email_service is None or not any(item.report for item in items):
        record.add_issue(
            "digest",
            (
                "Email delivery was requested but no email service is available."
                if email_service is None
                else "No update was explained, so there was nothing to send."
            ),
        )
        return False
    weeks: dict[str, list[DigestItem]] = {}
    for item in items:
        weeks.setdefault(_week_of(item.update), []).append(item)

    outcomes = []
    for week, week_items in weeks.items():
        issue = partial(_record_delivery_issue, record, week)
        try:
            sent = await deliver_digest(
                week_items,
                analyzer=analyzer,
                email_service=email_service,
                date_range=week,
                issue=issue,
            )
        except Exception as exc:
            issue("digest", "Digest delivery failed", error=exc)
            sent = False
        logger.info("weekly_digest_complete", week=week, updates=len(week_items), delivered=sent)
        outcomes.append(sent)
    return all(outcomes)


def _record_delivery_issue(
    record: RunRecord,
    week: str,
    stage: RunIssueStage,
    message: str,
    *,
    error: Optional[BaseException] = None,
    update: Optional[AzureUpdate] = None,
    **details: Any,
) -> None:
    if error is None:
        record.add_issue(stage, message, week_range=week, **details)
    else:
        record.add_exception_issue(
            stage, error, update=update, week_range=week, prefix=f"{message}: "
        )
