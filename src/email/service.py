"""Email service that delivers reports directly through Microsoft Graph sendMail."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from structlog import get_logger

from src.agent.models import AnalysisResult, ImpactSummary, extract_retirement_countdowns
from src.agent.scope import AnalysisScope
from src.config import Subscriber, get_settings
from src.error_logging import redact_text

if TYPE_CHECKING:
    from src.agent.hosted_client import HostedAgentAnalyzer
from src.email.templates import (
    CAPABILITY_CATEGORIES,
    EMAIL_COLORS,
    FONT_SIZE_PX,
    FONT_STACK_SANS,
    HTML_DIGEST_TEMPLATE,
    HTML_EMAIL_TEMPLATE,
    escape_email_text,
    format_action_items_html,
    format_additional_checks_html,
    format_batch_context_html,
    format_digest_intro_html,
    format_digest_table_header_html,
    format_digest_update_card_html,
    format_email_footer_html,
    format_email_masthead_html,
    format_email_section_html,
    format_environment_resources_html,
    format_environment_resources_text,
    format_impact_section_html,
    format_impact_section_text,
    format_quick_decision_html,
    format_report_annotations_html,
    format_report_annotations_text,
    format_report_header_html,
    format_resource_count_text,
    format_timeline_html,
    format_visual_assets_html,
    format_visual_assets_text,
    get_importance_level,
    get_labels,
    markdown_to_html,
    safe_archive_url,
    safe_email_href,
    safe_email_image_src,
)
from src.email.transport import (
    GraphMailTransport,
    LogicAppMailTransport,
    MailTransportError,
)
from src.i18n import get_language
from src.report_presentation import report_presentation
from src.rss.parser import AzureUpdate

logger = get_logger()


def _display_result(result: AnalysisResult) -> AnalysisResult:
    """Normalize a delivery-only copy without changing the canonical analysis."""
    display = report_presentation(
        result.model_dump(
            include={"update_category", "relevance_reason", "impact_details", "impact_summary"}
        )
    )
    return result.model_copy(
        update={
            "relevance_reason": display["relevance_reason"],
            "impact_details": (
                ImpactSummary(**display["impact_details"]) if display["impact_details"] else None
            ),
            "impact_summary": display["impact_summary"],
        }
    )


def _escape_braces(s: str) -> str:
    """Escape curly braces in strings to prevent format() errors in f-strings."""
    return s.replace("{", "{{").replace("}", "}}")


def _select_email_visual_assets(visual_assets: list, limit: int) -> list[dict[str, str]]:
    """Select accepted visual assets before applying a report-level budget."""
    selected: list[dict[str, str]] = []
    for asset in visual_assets or []:
        if (
            isinstance(asset, dict)
            and str(asset.get("alt") or "").strip()
            and safe_email_image_src(asset.get("url", ""))
        ):
            selected.append(asset)
        if len(selected) >= limit:
            break
    return selected


class EmailService:
    """Service for sending analysis reports via Logic App relay, Microsoft Graph, or console."""

    def __init__(self):
        """Initialize email service."""
        self.settings = get_settings()
        self._transport: Optional[GraphMailTransport | LogicAppMailTransport] = None
        self._use_email = self.settings.use_email
        self._transport_ready = bool(
            self.settings.mail_enabled
            and (
                (self.settings.email_sender_address or "").strip()
                or (self.settings.mail_logic_app_url or "").strip()
            )
        )
        # Secret- and recipient-free reason for the most recent failed digest send,
        # read by the orchestrator to explain an undelivered digest in run diagnostics.
        self.last_delivery_error: Optional[dict[str, Any]] = None

    def _record_delivery_error(self, exc: BaseException) -> None:
        """Keep a redacted, recipient-free reason for the latest failed delivery."""
        if isinstance(exc, MailTransportError):
            message = redact_text(str(exc))[:300] or "Mail transport rejected the message"
        else:
            message = f"Unexpected {type(exc).__name__} while sending mail"
        self.last_delivery_error = {
            "error_type": type(exc).__name__,
            "message": message,
            "status_code": getattr(exc, "status_code", None),
        }

    async def _submit(self, message: dict) -> dict:
        """Send one message through the shared Logic App relay or Microsoft Graph sendMail.

        Raises:
            MailTransportError: When mail is not configured or the transport rejects it.
        """
        if not self._transport_ready:
            raise MailTransportError("Mail delivery is not configured")
        if self._transport is None:
            logic_app_url = (getattr(self.settings, "mail_logic_app_url", None) or "").strip()
            try:
                if logic_app_url:
                    self._transport = LogicAppMailTransport(
                        callback_url=logic_app_url,
                        audience=getattr(self.settings, "mail_logic_app_audience", None),
                        timeout_s=self.settings.mail_timeout_s,
                    )
                else:
                    self._transport = GraphMailTransport(
                        self.settings.email_sender_address or "",
                        timeout_s=self.settings.mail_timeout_s,
                    )
            except ValueError as exc:
                raise MailTransportError(str(exc)) from None
        return await self._transport.send(message)

    def build_email_content(
        self,
        update: AzureUpdate,
        result: AnalysisResult,
        language: str = "ko",
        batch_stats: Optional[dict] = None,
        archive_url: str = "",
    ) -> dict:
        """Build email content from analysis result.

        Args:
            update: Original Azure Update
            result: Analysis result
            language: Language code for UI labels (default: ko)
            batch_stats: Optional batch filtering stats (total_updates, relevant_count)

        Returns:
            Email content dictionary
        """
        result = _display_result(result)
        L = get_labels(language)
        archive_url = safe_archive_url(archive_url)

        # Get urgency info
        urgency_value = (
            result.urgency.value if hasattr(result, "urgency") and result.urgency else "medium"
        )
        # One line summary
        one_line = (
            result.one_line_summary
            if hasattr(result, "one_line_summary") and result.one_line_summary
            else update.title[:80]
        )

        # Build HTML content from professional template
        relevance_value = (
            result.relevance.value if hasattr(result.relevance, "value") else str(result.relevance)
        )
        update_category = getattr(result, "update_category", "new_feature")
        impact_in_overview = update_category in CAPABILITY_CATEGORIES
        impact_html = format_impact_section_html(
            getattr(result, "impact_details", None),
            language,
            update_category=update_category,
            include_heading=not impact_in_overview,
            summary=result.impact_summary,
        )
        report_body_html = "".join(
            [
                format_email_section_html(
                    L["analysis_summary"],
                    markdown_to_html(result.relevance_reason or "", strip_headings=True)
                    + format_visual_assets_html(
                        getattr(result, "visual_assets", []), language, include_heading=False
                    )
                    + (impact_html if impact_in_overview else ""),
                ),
                format_environment_resources_html(
                    getattr(result, "relevance_evidence", ""),
                    result.affected_resources,
                    language,
                    update_category=update_category,
                    resource_queries=getattr(result, "resource_queries", []),
                    archive_url=archive_url,
                ),
                format_timeline_html(
                    result.action_items if hasattr(result, "action_items") else [],
                    update_category,
                    language,
                ),
                "" if impact_in_overview else impact_html,
                format_action_items_html(
                    result.action_items if hasattr(result, "action_items") else [],
                    result.recommendations,
                    language,
                    update_category=update_category,
                    affected_resources=result.affected_resources,
                ),
                format_additional_checks_html(
                    result.additional_checks if hasattr(result, "additional_checks") else [],
                    language,
                ),
            ]
        )
        report_body_html = format_report_annotations_html(
            report_body_html, result.reference_docs, language
        )

        html_content = HTML_EMAIL_TEMPLATE.format(
            html_lang=get_language(language).lang_attr,
            document_title=escape_email_text(update.title),
            preheader=escape_email_text(one_line),
            masthead_html=format_email_masthead_html(L["email_report_label"]),
            report_header_html=format_report_header_html(update, result, language, archive_url),
            # Batch context (filtering stats)
            batch_context_html=(
                format_batch_context_html(
                    batch_stats.get("total_updates", 0),
                    batch_stats.get("relevant_count", 0),
                    language,
                )
                if batch_stats
                else ""
            ),
            # Quick decision card
            quick_decision_html=format_quick_decision_html(result, language),
            report_body_html=report_body_html,
            footer_html=format_email_footer_html(
                language,
                datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            ),
        )

        # Build subject (urgency prefix for critical/high, relevance suffix for context)
        urgency_prefix = {
            "critical": L["urgency_prefix_critical"],
            "high": L["urgency_prefix_high"],
        }
        relevance_tag = ""
        if relevance_value == "opportunity":
            relevance_tag = " [FYI]"
        elif relevance_value == "not_relevant":
            relevance_tag = " [INFO]"
        prefix = urgency_prefix.get(urgency_value, "")

        # Use one_line_summary (concise) when available, fall back to title
        subject_text = one_line if one_line else update.title
        # Calculate remaining space for subject text
        # Email subject recommended max ~120 chars; reserve room for tags
        tag_part = f"[AzBrief]{' ' + prefix if prefix else ''}{relevance_tag} "
        max_text_len = 120 - len(tag_part)
        if len(subject_text) > max_text_len:
            subject_text = subject_text[: max_text_len - 1] + "…"
        subject = f"{tag_part}{subject_text}"

        # Build plain text version
        plain_content = self._build_plain_text(
            update,
            result,
            language,
            archive_url,
        )

        return {
            "subject": subject,
            "html_content": html_content,
            "plain_content": plain_content,
        }

    def _build_plain_text(
        self,
        update: AzureUpdate,
        result: AnalysisResult,
        language: str = "ko",
        archive_url: str = "",
    ) -> str:
        """Build plain text version of the email."""
        L = get_labels(language)
        archive_url = safe_archive_url(archive_url)
        urgency_value = (
            result.urgency.value.upper()
            if hasattr(result, "urgency") and result.urgency
            else "MEDIUM"
        )
        relevance_value = result.relevance.value if result.relevance else "unknown"
        one_line = (
            result.one_line_summary
            if hasattr(result, "one_line_summary") and result.one_line_summary
            else ""
        )
        one_line = " ".join(one_line.split())

        lines = [
            "=" * 60,
            f"AzBrief - Azure Update Analysis Report [{urgency_value}]",
            "=" * 60,
            "",
            update.title,
        ]

        if one_line:
            lines.append(one_line)

        published = update.published_date.strftime("%Y-%m-%d") if update.published_date else "-"
        lines.extend(
            [
                "",
                f"{L['urgency']}: {urgency_value} | {L['relevance']}: {relevance_value}",
                f"{L['published_date']}: {published}",
                f"{L['link']}: {update.link}",
            ]
        )
        if archive_url:
            lines.append(f"{L['archive_shared_original']}: {archive_url}")
        body_start = len(lines)
        lines.extend(
            [
                "",
                "-" * 40,
                L["analysis_summary"],
                "-" * 40,
                "",
                result.relevance_reason or L["no_analysis"],
                "",
            ]
        )

        visual_text = format_visual_assets_text(
            getattr(result, "visual_assets", []), language, include_heading=False
        )
        if visual_text:
            lines.extend(["-" * 40, visual_text, ""])

        impact_text = format_impact_section_text(
            result.impact_details,
            language,
            update_category=result.update_category,
            summary=result.impact_summary,
        )
        if impact_text:
            lines.extend(["-" * 40, impact_text, ""])

        update_cat = getattr(result, "update_category", "new_feature")
        skip_actions_categories = {"new_service", "region_expansion", "preview"}
        environment_text = format_environment_resources_text(
            getattr(result, "relevance_evidence", ""),
            result.affected_resources,
            language,
            update_cat,
            resource_queries=getattr(result, "resource_queries", []),
            archive_url=archive_url,
        )
        if environment_text:
            lines.extend(["-" * 40, environment_text, ""])

        # Action items (conditional by update category)
        if (
            update_cat not in skip_actions_categories
            and hasattr(result, "action_items")
            and result.action_items
        ):
            count_display = f"{len(result.action_items)}{L['count_suffix']}"
            lines.extend(
                [
                    "-" * 40,
                    f"{L['action_items']} ({count_display})",
                    "-" * 40,
                ]
            )
            for item in result.action_items:
                lines.append(f"  [{item.priority}] {item.task}")
                if item.target_resources:
                    lines.append(f"    {L['target']}: {', '.join(item.target_resources[:5])}")
                if item.procedure:
                    lines.append(f"    {L['procedure']}: {item.procedure}")
                if item.cli_command:
                    lines.append(f"    CLI: {item.cli_command}")
                if item.deadline:
                    lines.append(f"    {L['deadline']}: {item.deadline}")
                if item.risk_if_not_done:
                    lines.append(f"    {L['risk_if_not_done']}: {item.risk_if_not_done}")
                lines.append("")
        elif result.recommendations:
            lines.extend(
                [
                    "-" * 40,
                    L["recommendations"],
                    "-" * 40,
                ]
            )
            for i, rec in enumerate(result.recommendations, 1):
                lines.append(f"  {i}. {rec}")
            lines.append("")

        # Additional checks (open items first, references after)
        if hasattr(result, "additional_checks") and result.additional_checks:
            lines.extend(
                [
                    "-" * 40,
                    L["additional_checks"],
                    "-" * 40,
                ]
            )
            for check in result.additional_checks:
                lines.append(f"  - {check}")
            lines.append("")

        lines[body_start:] = [
            format_report_annotations_text(
                "\n".join(lines[body_start:]),
                result.reference_docs,
                language,
                overview_text=result.relevance_reason or L["no_analysis"],
            )
        ]
        lines.extend(
            [
                "",
                f"{L['disclaimer_title']}: {L['disclaimer_body']}",
                "",
                "=" * 60,
                L["footer_auto"],
                "=" * 60,
            ]
        )

        return "\n".join(lines)

    async def send_analysis_report(
        self,
        update: AzureUpdate,
        result: AnalysisResult,
        recipient: Optional[str] = None,
        language: str = "ko",
        batch_stats: Optional[dict] = None,
        archive_url: str = "",
    ) -> bool:
        """Send analysis report via email or print to console.

        Args:
            update: Original Azure Update
            result: Analysis result
            recipient: Optional override for recipient email
            language: Language code for UI labels
            batch_stats: Optional batch filtering stats (total_updates, relevant_count)

        Returns:
            True if report was sent/printed successfully
        """
        if self.settings.report_filtering_enabled and not result.should_notify:
            logger.info("Skipping notification - not relevant", update_id=update.id)
            return False

        email_content = self.build_email_content(
            update,
            result,
            language,
            batch_stats,
            archive_url,
        )

        # A console-managed subscriber supplies an explicit recipient even when
        # no static fallback recipient exists in the deployment environment.
        if not self._use_email and not (recipient and self._transport_ready):
            return self._print_to_console(update, result, email_content)

        logger.info(
            "Sending analysis report email",
            update_id=update.id,
            explicit_recipient=recipient is not None,
            relevance=result.relevance,
        )

        recipient = recipient or self.settings.email_recipient_address

        try:
            message = {
                "senderAddress": self.settings.email_sender_address,
                "recipients": {
                    "to": [{"address": recipient}],
                },
                "content": {
                    "subject": email_content["subject"],
                    "html": email_content["html_content"],
                    "plainText": email_content["plain_content"],
                },
            }

            send_result = await self._submit(message)

            logger.info(
                "Email sent successfully",
                message_id=send_result.get("id"),
                update_id=update.id,
            )
            return True

        except MailTransportError as e:
            # Retry once on transient workflow errors (408, 429, 5xx)
            if e.transient:
                import asyncio

                logger.warning(
                    "email_send_transient_error_retrying",
                    status_code=e.status_code,
                    update_id=update.id,
                )
                await asyncio.sleep(2)
                try:
                    await self._submit(message)
                    logger.info("email_send_retry_succeeded", update_id=update.id)
                    return True
                except Exception:
                    pass
            logger.error(
                "Failed to send email",
                error=redact_text(str(e)),
                error_type=type(e).__name__,
                status_code=e.status_code,
                update_id=update.id,
            )
            return False
        except Exception as e:
            logger.error(
                "Unexpected error sending email",
                error=redact_text(str(e)),
                error_type=type(e).__name__,
                update_id=update.id,
            )
            return False

    async def send_to_subscribers(
        self,
        update: AzureUpdate,
        base_result: AnalysisResult,
        analyzer: "HostedAgentAnalyzer",
        subscribers: list[Subscriber],
        archive_url: str = "",
    ) -> dict[str, bool]:
        """Send customized reports to multiple subscribers.

        Customizes reports for all subscribers in parallel, then sends
        emails in parallel. Subscribers without a role receive the base report.
        Respects subscriber alert_level: critical_only, important_and_above, all.

        Args:
            update: Original Azure Update
            base_result: Base analysis result (from analyze_update)
            analyzer: HostedAgentAnalyzer instance (for customize_for_subscriber)
            subscribers: List of subscriber profiles

        Returns:
            Dict mapping subscriber email → send success
        """
        import asyncio
        import time

        if self.settings.report_filtering_enabled and not base_result.should_notify:
            logger.info("Skipping subscriber notifications - not relevant", update_id=update.id)
            return {s.email: False for s in subscribers}

        # Phase 1: Customize all reports in parallel
        _t0 = time.time()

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

        scope_outcomes: dict[tuple[tuple[str, ...], ...], object] = {}
        if unique_scopes:
            semaphore = asyncio.Semaphore(max(1, self.settings.max_concurrent_analyses))

            async def _analyze_scoped(scope: AnalysisScope):
                async with semaphore:
                    return await analyzer.analyze_update(update, scope=scope)

            outcomes = await asyncio.gather(
                *[_analyze_scoped(scope) for scope in unique_scopes.values()],
                return_exceptions=True,
            )
            scope_outcomes = dict(zip(unique_scopes, outcomes))

        async def _customize(number: int, sub):
            scope = subscriber_scopes[sub.email]
            source_result = base_result
            if scope.is_bounded:
                source_result = scope_outcomes.get(_scope_key(scope))
                if isinstance(source_result, BaseException) or source_result is None:
                    logger.warning(
                        "subscriber_scoped_analysis_failed",
                        recipient=f"recipient #{number}",
                        update_id=update.id,
                        error=(
                            type(source_result).__name__
                            if isinstance(source_result, BaseException)
                            else "missing_result"
                        ),
                    )
                    return None
            try:
                return await analyzer.customize_for_subscriber(source_result, sub, update)
            except Exception as e:
                logger.error(
                    "Customization failed",
                    recipient=f"recipient #{number}",
                    update_id=update.id,
                    error=redact_text(str(e)),
                    error_type=type(e).__name__,
                )
                return source_result

        customized_results = await asyncio.gather(
            *[_customize(number, s) for number, s in enumerate(subscribers, start=1)]
        )

        _custom_elapsed = time.time() - _t0
        logger.info(
            "All subscriber reports customized",
            count=len(subscribers),
            elapsed=f"{_custom_elapsed:.1f}s",
        )

        # Phase 2: Send all emails in parallel
        _t1 = time.time()

        async def _send(number: int, sub, result):
            recipient_label = f"recipient #{number}"
            try:
                if result is None:
                    return False
                if self.settings.report_filtering_enabled and not result.should_notify:
                    logger.info(
                        "Subscriber report skipped - not relevant to role",
                        recipient=recipient_label,
                        role=sub.role,
                    )
                    return False

                # Priority-based delivery filtering
                alert_level = getattr(sub, "alert_level", "all") or "all"
                urg = result.urgency.value if hasattr(result.urgency, "value") else "medium"
                if alert_level == "critical_only" and urg != "critical":
                    logger.info(
                        "Subscriber report filtered by alert_level",
                        recipient=recipient_label,
                        alert_level=alert_level,
                        urgency=urg,
                    )
                    return False
                if alert_level == "important_and_above" and urg not in ("critical", "high"):
                    logger.info(
                        "Subscriber report filtered by alert_level",
                        recipient=recipient_label,
                        alert_level=alert_level,
                        urgency=urg,
                    )
                    return False

                sent = await self.send_analysis_report(
                    update,
                    result,
                    recipient=sub.email,
                    language=sub.language,
                    archive_url=("" if subscriber_scopes[sub.email].is_bounded else archive_url),
                )
                logger.info("Subscriber report sent", recipient=recipient_label, sent=sent)
                return sent
            except Exception as e:
                logger.error(
                    "Failed to send to subscriber",
                    recipient=recipient_label,
                    error=redact_text(str(e)),
                    error_type=type(e).__name__,
                )
                return False

        send_results = await asyncio.gather(
            *[
                _send(number, s, r)
                for number, (s, r) in enumerate(zip(subscribers, customized_results), start=1)
            ]
        )

        _send_elapsed = time.time() - _t1
        logger.info(
            "All subscriber emails sent",
            count=len(subscribers),
            elapsed=f"{_send_elapsed:.1f}s",
        )

        return {s.email: sent for s, sent in zip(subscribers, send_results)}

    def _print_to_console(
        self,
        update: AzureUpdate,
        result: AnalysisResult,
        email_content: dict,
    ) -> bool:
        """Print analysis report to console instead of sending email.

        Args:
            update: Original Azure Update
            result: Analysis result
            email_content: Formatted email content

        Returns:
            True always (console print is always successful)
        """
        logger.info(
            "Email not configured - printing to console",
            update_id=update.id,
            relevance=result.relevance,
        )

        # Print formatted console output
        print("\n" + "=" * 80)
        print("📢 AZBRIEF ANALYSIS REPORT")
        print("=" * 80)
        print(f"\n📌 Subject: {email_content['subject']}")
        print(f"\n🔗 Update URL: {update.link}")
        print(f"📅 Published: {update.published_date}")
        print(f"\n📊 Relevance: {result.relevance.value}")
        print(f"\n💬 Analysis:")
        print("-" * 40)
        print(result.relevance_reason)
        print("-" * 40)

        if result.affected_resources:
            print(f"\n🎯 Affected Resources ({len(result.affected_resources)}):")
            display_limit = 100
            for resource in result.affected_resources[:display_limit]:
                sub = resource.get("subscription", resource.get("subscriptionId", ""))
                rg = resource.get("resourceGroup", "")
                loc_parts = []
                if sub:
                    loc_parts.append(sub)
                if rg:
                    loc_parts.append(rg)
                loc_str = f" [{' / '.join(loc_parts)}]" if loc_parts else ""
                print(
                    f"   - {resource.get('name', 'Unknown')} ({resource.get('type', 'Unknown')}){loc_str}"
                )
            if len(result.affected_resources) > display_limit:
                print(f"   ... and {len(result.affected_resources) - display_limit} more")

        if result.recommendations:
            print(f"\n💡 Recommendations:")
            for i, rec in enumerate(result.recommendations, 1):
                print(f"   {i}. {rec}")

        if result.impact_summary:
            print(f"\n📝 Impact Summary:")
            print(f"   {result.impact_summary[:500]}")

        if result.reference_docs:
            print(f"\n📚 Reference Documents:")
            for doc in result.reference_docs[:10]:
                if isinstance(doc, dict):
                    title = doc.get("title", "Document")
                    url = doc.get("url", "")
                    print(f"   - {title}")
                    print(f"     {url}")
                elif isinstance(doc, str):
                    print(f"   - {doc}")

        print("\n" + "=" * 80)
        print("[Console output mode - set MAIL_LOGIC_APP_URL to enable email]")
        print("=" * 80 + "\n")

        return True

    # ================================================================
    # Digest — consolidated email for multiple updates
    # ================================================================

    def _build_retirement_countdown_html(
        self,
        items: list[dict],
        language: str = "ko",
    ) -> str:
        """Build retirement countdown HTML section for the digest items.

        Shows active retirements with D-day countdown, sorted by urgency.

        Args:
            items: Digest items containing analyzed updates.
            language: Language code for labels

        Returns:
            HTML string (empty if no active retirements)
        """
        countdowns = extract_retirement_countdowns(items)
        if not countdowns:
            return ""

        L = get_labels(language)
        retirement_title = L["retirement_countdown"]

        rows_html = ""
        for item in countdowns[:8]:  # Limit to 8
            days = item.get("days_remaining")
            title = escape_email_text(item.get("title", ""))
            count = item.get("affected_resource_count", 0)
            retirement_date = item.get("retirement_date") or L["retirement_date_unconfirmed"]

            # Color based on urgency
            if days is not None and days <= 30:
                day_color = EMAIL_COLORS["danger"]
            elif days is not None and days <= 90:
                day_color = EMAIL_COLORS["warning"]
            else:
                day_color = EMAIL_COLORS["success"]

            day_text = f"D-{days:03d}" if days is not None and days >= 0 else "D-???"
            if days is not None and days < 0:
                day_text = f"D+{abs(days):03d}"
                day_color = EMAIL_COLORS["danger"]

            rows_html += f"""<tr>
                <td class="azb-countdown-day" width="80" style="padding: 14px 12px 14px 0; vertical-align: top; font-size: 17px; font-weight: 700; font-variant-numeric: tabular-nums; color: {day_color}; border-bottom: 1px solid {EMAIL_COLORS['line']};">{day_text}</td>
                <td style="padding: 14px 0; border-bottom: 1px solid {EMAIL_COLORS['line']}; overflow-wrap: anywhere;">
                    <p style="margin: 0; font-size: {FONT_SIZE_PX['body']}px; font-weight: 600; color: {EMAIL_COLORS['ink']}; line-height: 1.8;">{title}</p>
                    <p style="margin: 6px 0 0; font-size: 12px; color: {EMAIL_COLORS['muted']};">{escape_email_text(retirement_date)} &middot; {L['col_resource']}: {escape_email_text(count)}</p>
                </td>
            </tr>"""

        return format_email_section_html(
            retirement_title,
            '<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" '
            f'class="azb-countdown" style="table-layout: fixed; border-collapse: collapse;">{rows_html}</table>',
        )

    def _build_update_detail_html(
        self,
        update: AzureUpdate,
        result: AnalysisResult,
        index: int,
        language: str = "ko",
        archive_url: str = "",
        visual_assets: Optional[list[dict[str, str]]] = None,
    ) -> str:
        """Build the full analysis detail section for one update inside a digest.

        Includes: header, analysis summary, environment relevance, impact, affected resources,
        action items, references, additional checks.

        Args:
            update: AzureUpdate object
            result: AnalysisResult object
            index: 1-based index of this update in the digest
            language: Language code

        Returns:
            HTML rows to embed inside the digest table.
        """
        L = get_labels(language)
        update_category = getattr(result, "update_category", "new_feature")
        impact_in_overview = update_category in CAPABILITY_CATEGORIES

        # Build each section via existing helpers
        analysis_html = markdown_to_html(result.relevance_reason or "", strip_headings=True)
        environment_html = format_environment_resources_html(
            result.relevance_evidence,
            result.affected_resources,
            language,
            update_category=update_category,
            resource_queries=getattr(result, "resource_queries", []),
            archive_url=archive_url,
        )
        timeline_html = format_timeline_html(
            result.action_items if hasattr(result, "action_items") else [],
            update_category,
            language,
        )
        impact_html = format_impact_section_html(
            result.impact_details if hasattr(result, "impact_details") else None,
            language,
            update_category=update_category,
            include_heading=not impact_in_overview,
            summary=result.impact_summary,
        )
        actions_html = format_action_items_html(
            result.action_items if hasattr(result, "action_items") else [],
            result.recommendations,
            language,
            update_category=update_category,
            affected_resources=result.affected_resources,
        )
        checks_html = format_additional_checks_html(
            result.additional_checks if hasattr(result, "additional_checks") else [],
            language,
        )
        visuals_html = format_visual_assets_html(
            visual_assets or [], language, max_assets=1, include_heading=False
        )
        analysis_html += visuals_html
        if impact_in_overview:
            analysis_html += impact_html
            impact_html = ""

        body_html = f"""<tr><td class="azb-digest-detail" style="padding: 0;">
<a name="azbrief-detail-{index}" id="azbrief-detail-{index}"></a>
    <table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="table-layout: fixed;">
{format_report_header_html(update, result, language, archive_url, index)}
{format_quick_decision_html(result, language)}
{format_email_section_html(L['analysis_summary'], analysis_html)}
{environment_html}{timeline_html}{impact_html}{actions_html}{checks_html}
</table></td></tr>"""
        return format_report_annotations_html(body_html, result.reference_docs, language)

    def build_digest_content(
        self,
        items: list[dict],
        date_range: str = "",
        language: str = "ko",
    ) -> dict:
        """Build a single digest email from multiple analysis results.

        Each item in ``items`` is a dict with:
        - ``update``: AzureUpdate
        - ``result``: AnalysisResult or None (if skipped)
        - ``skip_reason``: str (empty if analyzed)

        Args:
            items: List of analyzed/skipped update dicts (max ~10).
            date_range: Display string like "2026-04-15 ~ 2026-04-17".
            language: Language code for UI labels.

        Returns:
            Dict with ``subject``, ``html_content``, ``plain_content``.
        """
        items = [
            {**item, "result": _display_result(item["result"])} if item.get("result") else item
            for item in items
        ]
        L = get_labels(language)

        # Classify items by importance (high / medium / low)
        high_items = []  # important: directly relevant, high/critical urgency
        medium_items = []  # normal: relevant but moderate, or opportunity
        low_items = []  # FYI: not directly relevant

        for item in items:
            result = item.get("result")
            skip_reason = item.get("skip_reason", "")
            if skip_reason or result is None:
                low_items.append(item)
                continue
            urg = result.urgency.value if hasattr(result.urgency, "value") else "medium"
            rel = result.relevance.value if hasattr(result.relevance, "value") else "unknown"
            imp = getattr(result, "importance", "") or ""
            importance = get_importance_level(urg, rel, imp)
            if importance == "high":
                high_items.append(item)
            elif importance == "medium":
                medium_items.append(item)
            else:
                low_items.append(item)

        high_count = len(high_items)
        medium_count = len(medium_items)
        low_count = len(low_items)

        # --- Subject line ---
        if high_count > 0:
            prefix = (
                L["urgency_prefix_critical"]
                if any(
                    (it["result"].urgency.value if hasattr(it["result"].urgency, "value") else "")
                    == "critical"
                    for it in high_items
                    if it.get("result")
                )
                else L["urgency_prefix_high"]
            )
            subject = f"[AzBrief] {prefix} {L['importance_high']} {high_count} | {date_range}"
        elif medium_count > 0:
            subject = f"[AzBrief] {L['importance_medium']} {medium_count} | {date_range}"
        else:
            subject = f"[AzBrief] {L['importance_low']} {low_count} | {date_range}"
        if len(subject) > 120:
            subject = subject[:119] + "\u2026"

        # --- Ordered list: sorted by importance → impact → job_relevance (high first) ---
        analyzed_items = []
        for group in [high_items, medium_items, low_items]:
            for item in group:
                if item.get("result") and not item.get("skip_reason"):
                    analyzed_items.append(item)
        non_analyzed = [item for item in items if not item.get("result") or item.get("skip_reason")]

        # Fine-grained sort within each importance tier:
        # importance (high>medium>low) → impact_level → job_relevance
        _LEVEL_ORDER = {"high": 0, "medium": 1, "low": 2, "": 3}

        def _sort_key(item):
            r = item.get("result")
            if not r:
                return (3, 3, 3)
            urg = r.urgency.value if hasattr(r.urgency, "value") else "medium"
            rel = r.relevance.value if hasattr(r.relevance, "value") else "unknown"
            imp_raw = getattr(r, "importance", "") or ""
            importance = get_importance_level(urg, rel, imp_raw)
            impact = getattr(r, "impact_level", "") or ""
            job_rel = getattr(r, "job_relevance", "") or ""
            return (
                _LEVEL_ORDER.get(importance, 3),
                _LEVEL_ORDER.get(impact, 3),
                _LEVEL_ORDER.get(job_rel, 3),
            )

        analyzed_items.sort(key=_sort_key)

        # --- Build summary cards with anchor links ---
        cards_html = format_digest_table_header_html(language)
        anchor_idx = 0
        for item in analyzed_items:
            anchor_idx += 1
            cards_html += format_digest_update_card_html(
                item["update"],
                item.get("result"),
                item.get("skip_reason", ""),
                language,
                anchor_index=anchor_idx,
            )
        for item in non_analyzed:
            cards_html += format_digest_update_card_html(
                item["update"],
                item.get("result"),
                item.get("skip_reason", ""),
                language,
                anchor_index=0,
            )

        # --- Build per-update detail sections (all analyzed updates) ---
        details_html = ""
        detail_idx = 0
        visual_budget = 4
        for item in analyzed_items:
            detail_idx += 1
            result_visuals = list(getattr(item["result"], "visual_assets", []) or [])
            detail_visuals = (
                _select_email_visual_assets(result_visuals, 1) if visual_budget > 0 else []
            )
            visual_budget -= len(detail_visuals)
            details_html += self._build_update_detail_html(
                item["update"],
                item["result"],
                detail_idx,
                language,
                item.get("archive_url", ""),
                detail_visuals,
            )

        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        # --- Build retirement countdown section ---
        scoped_delivery = any(item.get("subscriber_scope_bounded") for item in items)
        retirement_html = (
            "" if scoped_delivery else self._build_retirement_countdown_html(items, language)
        )

        # --- Assemble full HTML ---
        summary_table = (
            '<a name="azbrief-summary" id="azbrief-summary"></a>'
            '<table cellspacing="0" cellpadding="0" border="0" width="100%" '
            'class="azb-digest-table" style="table-layout: fixed; border-collapse: collapse;">'
            f"{cards_html}</table>"
        )
        html_content = HTML_DIGEST_TEMPLATE.format(
            html_lang=get_language(language).lang_attr,
            document_title=escape_email_text(L["digest_title"]),
            preheader=escape_email_text(L["digest_total"].format(total=len(items))),
            masthead_html=format_email_masthead_html(L["email_report_label"], date_range),
            digest_intro_html=format_digest_intro_html(
                len(items),
                high_count,
                medium_count,
                low_count - len(non_analyzed),
                len(non_analyzed),
                language,
            ),
            summary_table_html=format_email_section_html(
                L["email_contents"], summary_table, full_width=True
            ),
            retirement_html=retirement_html,
            details_html=details_html,
            footer_html=format_email_footer_html(language, generated_at),
        )

        plain_content = self._build_digest_plain_text(
            items,
            date_range,
            language,
        )

        return {
            "subject": subject,
            "html_content": html_content,
            "plain_content": plain_content,
        }

    @staticmethod
    def _build_digest_plain_text(
        items: list[dict],
        date_range: str,
        language: str = "ko",
    ) -> str:
        """Build plain text version of the digest email."""
        L = get_labels(language)
        lines = [
            "=" * 60,
            f"AzBrief — {L['digest_title']}",
            f"{date_range}",
            "=" * 60,
            "",
        ]
        idx = 0
        for item in items:
            idx += 1
            update = item["update"]
            result = item.get("result")
            skip_reason = item.get("skip_reason", "")
            title = update.title[:60]

            if skip_reason or result is None:
                lines.append(f"  {idx}. [SKIP] {title}")
                if skip_reason:
                    lines.append(f"     {skip_reason}")
                lines.append("")
                continue

            urg = result.urgency.value.upper() if hasattr(result.urgency, "value") else "?"
            rel = result.relevance.value if hasattr(result.relevance, "value") else "?"
            one_line = " ".join((result.one_line_summary or "").split())
            affected = format_resource_count_text(
                result.affected_resources,
                language,
                resource_queries=getattr(result, "resource_queries", []),
            )
            actions = len(result.action_items) if hasattr(result, "action_items") else 0

            lines.append(f"  {idx}. [{urg}] {title}")
            lines.append(
                f"     {L['relevance']}: {rel} | {L['affected_resources']}: {affected} | {L['action_items']}: {actions}{L['count_suffix']}"
            )
            if one_line:
                lines.append(f"     {one_line}")
            lines.append(f"     {update.link}")
            archive_url = safe_archive_url(item.get("archive_url", ""))
            if archive_url:
                lines.append(f"     {L['archive_shared_original']}: {archive_url}")
            lines.append("")

        # --- Detailed analysis per update ---
        lines.extend(["", "=" * 60, ""])
        detail_idx = 0
        visual_budget = 4
        for item in items:
            result = item.get("result")
            if not result or item.get("skip_reason"):
                continue
            detail_idx += 1
            update = item["update"]
            urg = result.urgency.value.upper() if hasattr(result.urgency, "value") else "?"
            lines.extend(
                [
                    "-" * 60,
                    f"[{detail_idx}] [{urg}] {update.title}",
                    "-" * 60,
                    "",
                ]
            )
            detail_start = len(lines)
            if result.relevance_reason:
                lines.extend([result.relevance_reason, ""])
            result_visuals = list(getattr(result, "visual_assets", []) or [])
            detail_visuals = (
                _select_email_visual_assets(result_visuals, 1) if visual_budget > 0 else []
            )
            visual_text = format_visual_assets_text(
                detail_visuals, language, max_assets=1, include_heading=False
            )
            if visual_text:
                lines.extend([visual_text, ""])
                visual_budget -= 1
            impact_text = format_impact_section_text(
                result.impact_details,
                language,
                update_category=result.update_category,
                include_heading=False,
                summary=result.impact_summary,
            )
            if impact_text:
                lines.append(impact_text)
                lines.append("")
            environment_text = format_environment_resources_text(
                getattr(result, "relevance_evidence", ""),
                result.affected_resources,
                language,
                getattr(result, "update_category", "new_feature"),
                resource_queries=getattr(result, "resource_queries", []),
                archive_url=item.get("archive_url", ""),
            )
            if environment_text:
                lines.extend([environment_text, ""])
            if hasattr(result, "action_items") and result.action_items:
                lines.append(
                    f"{L['action_items']} ({len(result.action_items)}{L['count_suffix']}):"
                )
                for ai in result.action_items:
                    task = ai.task if hasattr(ai, "task") else str(ai)
                    dl = ai.deadline if hasattr(ai, "deadline") and ai.deadline else ""
                    lines.append(f"  - {task}" + (f" ({L['deadline']}: {dl})" if dl else ""))
                lines.append("")
            checks = getattr(result, "additional_checks", [])
            if checks:
                lines.extend([L["additional_checks"], *(f"  - {check}" for check in checks), ""])
            lines[detail_start:] = [
                format_report_annotations_text(
                    "\n".join(lines[detail_start:]),
                    result.reference_docs,
                    language,
                    overview_text=result.relevance_reason or "",
                )
            ]

        lines.extend(
            [
                "-" * 60,
                f"{L['disclaimer_title']}: {L['disclaimer_body']}",
            ]
        )
        return "\n".join(lines)

    async def send_digest_report(
        self,
        items: list[dict],
        date_range: str = "",
        recipient: Optional[str] = None,
        language: str = "ko",
    ) -> bool:
        """Send a consolidated digest email for the supplied reporting period.

        Args:
            items: List of dicts, each with ``update``, ``result``, ``skip_reason``.
            date_range: Display string (e.g. "2026-04-15 ~ 2026-04-17").
            recipient: Optional override for recipient email.
            language: Language code.

        Returns:
            True if sent/printed successfully.
        """
        self.last_delivery_error = None
        if not items:
            logger.info("No items for digest — skipping")
            self.last_delivery_error = {
                "error_type": "NoItems",
                "message": "The digest had no items to send",
                "status_code": None,
            }
            return False

        email_content = self.build_digest_content(items, date_range, language)

        if not self._use_email and not (recipient and self._transport_ready):
            # Console output
            print("\n" + "=" * 80)
            print(f"📧 {email_content['subject']}")
            print("=" * 80)
            print(email_content["plain_content"])
            print("=" * 80 + "\n")
            return True

        logger.info(
            "Sending digest report",
            explicit_recipient=recipient is not None,
            update_count=len(items),
            date_range=date_range,
            language=language,
        )
        recipient = recipient or self.settings.email_recipient_address

        try:
            message = {
                "senderAddress": self.settings.email_sender_address,
                "recipients": {
                    "to": [{"address": recipient}],
                },
                "content": {
                    "subject": email_content["subject"],
                    "html": email_content["html_content"],
                    "plainText": email_content["plain_content"],
                },
            }

            send_result = await self._submit(message)
            logger.info(
                "Digest email sent",
                update_count=len(items),
                date_range=date_range,
                message_id=send_result.get("id") if isinstance(send_result, dict) else None,
            )
            return True

        except MailTransportError as e:
            self._record_delivery_error(e)
            logger.error(
                "Failed to send digest",
                error=self.last_delivery_error["message"],
                error_type=type(e).__name__,
                status_code=e.status_code,
                date_range=date_range,
            )
            return False
        except Exception as e:
            self._record_delivery_error(e)
            logger.error(
                "Unexpected error sending digest",
                error=redact_text(str(e)),
                error_type=type(e).__name__,
                date_range=date_range,
            )
            return False
