"""Adapts finished explainers to every recipient and sends the digests."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, Callable, Optional, Sequence

from structlog import get_logger

from src.admin.configuration import get_admin_configuration
from src.agent.analyzer import UpdateAnalyzer
from src.agent.models import UpdateReport
from src.agent.scope import AnalysisScope
from src.config import Subscriber, get_settings
from src.email.digest import DigestItem
from src.email.service import EmailService

logger = get_logger()

# Called with a stage, a message, and details such as ``error`` or ``update``.
IssueSink = Callable[..., None]


def log_issue(stage: str, message: str, **details: Any) -> None:
    """Sink for deliveries outside of a tracked run."""
    error = details.get("error")
    logger.warning(
        "delivery_issue",
        stage=stage,
        message=message,
        update_id=getattr(details.get("update"), "id", ""),
        error_type=type(error).__name__ if error else "",
    )


async def deliver_digest(
    items: Sequence[DigestItem],
    *,
    analyzer: UpdateAnalyzer,
    email_service: EmailService,
    date_range: str = "",
    recipient: str = "",
    issue: IssueSink = log_issue,
) -> bool:
    """Send one digest to every subscriber, or to the default recipient without subscribers.

    Args:
        items: Updates of one period over the whole environment.
        analyzer: Translates, narrows, and rates reports for a subscriber.
        email_service: Mail delivery.
        date_range: Period shown in the message.
        recipient: Send only to this address, with the subscriber's profile if there is one.
        issue: Receives every problem. Recipients are identified by position only.

    Returns:
        True when every recipient was served.
    """
    subscribers = await get_admin_configuration().get_subscribers()
    if recipient:
        wanted = recipient.strip().casefold()
        subscribers = [item for item in subscribers if item.email.strip().casefold() == wanted]
    if not subscribers:
        sent = await email_service.send_digest(items, date_range=date_range, recipient=recipient)
        if not sent:
            _not_delivered(issue, email_service, "the default recipient")
        return sent

    editions = _Editions(items, analyzer, issue)
    outcomes = await asyncio.gather(
        *(
            _serve(number, subscriber, editions, email_service, date_range)
            for number, subscriber in enumerate(subscribers, start=1)
        ),
        return_exceptions=True,
    )
    for number, outcome in enumerate(outcomes, start=1):
        if isinstance(outcome, BaseException):
            issue("delivery", f"Digest for recipient #{number} failed", error=outcome)
    return all(outcome is True for outcome in outcomes)


async def _serve(
    number: int,
    subscriber: Subscriber,
    editions: "_Editions",
    email_service: EmailService,
    date_range: str,
) -> bool:
    items = await editions.get(subscriber.language, AnalysisScope.from_subscriber(subscriber))
    items = [item for item in items if _wanted(item.report, subscriber.alert_level)]
    if not items:
        logger.info("digest_not_needed", recipient=f"#{number}", alert_level=subscriber.alert_level)
        return True
    try:
        ratings = await editions.analyzer.rate_for_role(
            [item.report for item in items if item.report], subscriber
        )
    except Exception as exc:
        editions.issue(
            "digest", f"Role relevance for recipient #{number} could not be rated", error=exc
        )
        ratings = {}
    sent = await email_service.send_digest(
        [replace(item, role_fit=ratings.get(item.update.id)) for item in items],
        date_range=date_range,
        recipient=subscriber.email,
        language=subscriber.language,
    )
    if not sent:
        _not_delivered(editions.issue, email_service, f"recipient #{number}")
    return sent


def _wanted(report: Optional[UpdateReport], alert_level: str) -> bool:
    """Apply the notification level a subscriber asked for."""
    if report is None or alert_level == "all":
        return True
    if alert_level == "critical_only":
        return bool(report.actions) or report.impact_level == "high"
    return bool(report.actions) or report.applies or report.importance != "low"


def _not_delivered(issue: IssueSink, email_service: EmailService, recipient: str) -> None:
    detail = email_service.last_delivery_error or {}
    reason = detail.get("message") or "the mail transport reported no delivery"
    issue(
        "delivery",
        f"Digest for {recipient} was not delivered: {reason}",
        error_type=detail.get("error_type") or "",
        status_code=detail.get("status_code"),
    )


class _Editions:
    """Versions of the reports, built once for all recipients with the same needs."""

    def __init__(self, items: Sequence[DigestItem], analyzer: UpdateAnalyzer, issue: IssueSink):
        self._items = list(items)
        self.analyzer = analyzer
        self.issue = issue
        self._slots = asyncio.Semaphore(get_settings().max_concurrent_analyses)
        self._built: dict[tuple[str, str], asyncio.Task[list[DigestItem]]] = {}

    async def get(self, language: str, scope: AnalysisScope) -> list[DigestItem]:
        """Reports in a language, limited to a scope."""
        key = (language, scope.model_dump_json())
        if key not in self._built:
            self._built[key] = asyncio.create_task(self._build(language, scope))
        return await asyncio.shield(self._built[key])

    async def _build(self, language: str, scope: AnalysisScope) -> list[DigestItem]:
        if scope.is_bounded:
            items = await self.get(language, AnalysisScope())
            return list(await asyncio.gather(*(self._narrow(item, scope) for item in items)))
        return list(
            await asyncio.gather(*(self._translate(item, language) for item in self._items))
        )

    async def _translate(self, item: DigestItem, language: str) -> DigestItem:
        if item.report is None or item.report.language == language:
            return item
        try:
            async with self._slots:
                report = await self.analyzer.translate(item.report, language)
        except Exception as exc:
            self.issue(
                "digest",
                f"Translation to '{language}' failed; the original report is sent instead",
                error=exc,
                update=item.update,
            )
            return item
        return replace(item, report=report)

    async def _narrow(self, item: DigestItem, scope: AnalysisScope) -> DigestItem:
        # 공용 아카이브에는 담당 범위 밖의 리소스도 있으므로 링크를 싣지 않는다.
        report = None
        if item.report is not None:
            try:
                async with self._slots:
                    report = await self.analyzer.narrow(item.report, scope)
            except Exception as exc:
                self.issue(
                    "digest",
                    "The report could not be limited to a subscriber scope and is withheld",
                    error=exc,
                    update=item.update,
                )
        return replace(item, report=report, archive_url="")
