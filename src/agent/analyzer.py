"""Turns one Azure Update into an explainer for this organization.

    collect documents -> research (agent + tools) -> write (agent) -> check -> illustrate (agent)
    -> edit (agent)

The process runs in the web app and the WebJob. Only the model calls leave it, addressed to
the Prompt Agents of the configured Foundry project.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional, Sequence, TypeVar

from pydantic import BaseModel, ValidationError
from structlog import get_logger
from structlog.contextvars import bound_contextvars

from src.agent.audience import narrow_report
from src.agent.checks import finalize, find_issues
from src.agent.documents import Document, DocumentLibrary
from src.agent.editing import CopyDesk
from src.agent.environment import describe_environment
from src.agent.foundry import AgentReply, FoundryAgentError, FoundryAgents
from src.agent.illustrating import IllustrationDesk, Illustrations
from src.agent.models import RoleFit, UpdateReport
from src.agent.research import MAX_TOOL_ROUNDS, ResearchNotes, ResearchSession, research_request
from src.agent.scope import AnalysisScope
from src.agent.telemetry import traced_span
from src.agent.writing import (
    Draft,
    announcement_text,
    apply_translation,
    revision_request,
    to_report,
    translation_problems,
    translation_request,
    writer_documents,
    writing_material,
    writing_request,
)
from src.config import Settings, Subscriber, get_settings
from src.i18n import get_language
from src.i18n.labels import get_labels
from src.rss.parser import AzureUpdate, AzureUpdateParser
from src.services.cost_management import CostManagementService
from src.services.microsoft_learn import MicrosoftLearnService
from src.services.resource_graph import ResourceGraphService
from src.services.shared_result import SharedResult

logger = get_logger()

ENVIRONMENT_TTL_S = 3600
RATED_UPDATES_PER_REQUEST = 40
PICTURE_CORRECTIONS = 3

Answer = TypeVar("Answer", bound=BaseModel)
OrganizationSource = Callable[[], Awaitable[str]]


class UpdateAnalyzer:
    """Owns the long-lived clients and runs the steps for each update."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        organization: Optional[OrganizationSource] = None,
        agents: Optional[FoundryAgents] = None,
        learn: Optional[MicrosoftLearnService] = None,
        graph: Optional[ResourceGraphService] = None,
        costs: Optional[CostManagementService] = None,
    ):
        self.settings = settings or get_settings()
        self._organization = organization or self._configured_organization
        self._agents = agents or FoundryAgents(self.settings)
        self._learn = learn or MicrosoftLearnService()
        self._graph = graph or ResourceGraphService()
        self._costs = costs or CostManagementService()
        self._environment = SharedResult(
            lambda: describe_environment(self._graph), ENVIRONMENT_TTL_S
        )

    async def close(self) -> None:
        """Release network clients."""
        await self._learn.close()
        await self._agents.close()

    async def analyze_update(self, update: AzureUpdate) -> UpdateReport:
        """Research, write, check, illustrate, and edit the explainer of one update.

        Raises:
            FoundryAgentError: An agent did not deliver a usable answer.
        """
        trace_id = uuid.uuid4().hex[:16]
        started = time.monotonic()
        with (
            bound_contextvars(trace_id=trace_id, update_id=update.id),
            traced_span("analyze_update", update_id=update.id, trace_id=trace_id),
        ):
            library, environment, organization = await asyncio.gather(
                self._collect_documents(update),
                self._environment.get(),
                self._organization(),
            )
            collected = time.monotonic()
            announcement = announcement_text(update)
            today = datetime.now(timezone.utc).date().isoformat()
            language = self.settings.report_language
            session = ResearchSession(library, self._graph, self._costs)
            research = await self._agents.invoke(
                "researcher",
                research_request(
                    announcement=announcement,
                    library=library,
                    environment=environment,
                    organization=organization,
                    language=get_language(language).english_name,
                    today=today,
                ),
                call_tool=session.call,
                max_tool_rounds=MAX_TOOL_ROUNDS,
                review=session.review,
                trace_id=trace_id,
            )
            notes = _parse(ResearchNotes, research, "researcher", trace_id)
            groups, _ = await asyncio.gather(
                session.impact_groups(notes), library.read(notes.documents)
            )
            documents = writer_documents(library, notes)

            material = writing_material(
                announcement=announcement,
                library=library,
                documents=documents,
                session=session,
                notes=notes,
                groups=groups,
                organization=organization,
                environment=environment,
            )
            request = writing_request(material, language, today)

            async def write(prompt: str) -> tuple[Draft, UpdateReport, AgentReply]:
                reply = await self._agents.invoke("writer", prompt, trace_id=trace_id)
                draft = _parse(Draft, reply, "writer", trace_id)
                report = to_report(
                    draft,
                    update=update,
                    language=language,
                    library=library,
                    groups=groups,
                    notes=notes,
                    trace_id=trace_id,
                )
                return draft, report, reply

            draft, report, written = await write(request)
            replies = [research, written]
            issues = find_issues(report, material)
            if issues:
                logger.info("draft_revision_requested", issues=issues)
                _, report, revised = await write(revision_request(request, draft, issues))
                replies.append(revised)
            report, changes = finalize(report, material, get_labels(language)["unverified_values"])
            desk = IllustrationDesk(
                report,
                announcement=announcement,
                library=library,
                documents=documents,
                material=material,
            )
            report, (illustrated, drawn) = await asyncio.gather(
                self._review_commands(report, documents, trace_id),
                self._illustrate(desk, trace_id),
            )
            replies += drawn
            report = report.model_copy(
                update={"body": illustrated.body, "figures": illustrated.figures}
            )
            report, read = await self._edit(report, trace_id)
            replies += read

        logger.info(
            "analysis_complete",
            update_id=update.id,
            trace_id=trace_id,
            relevance=report.relevance.value,
            category=report.category,
            actions=len(report.actions),
            impact_groups=[group.resource_count for group in report.impact_groups],
            figures=[
                figure.scene.kind if figure.scene else figure.kind for figure in report.figures
            ],
            documents=len(documents),
            document_ids=[document.url for document in documents],
            queries=len(session.queries),
            tool_calls=session.calls,
            tool_failures=session.failures,
            revised=bool(issues),
            final_changes=changes,
            requests=sum(reply.requests for reply in replies),
            input_tokens=sum(reply.input_tokens for reply in replies),
            cached_tokens=sum(reply.cached_tokens for reply in replies),
            output_tokens=sum(reply.output_tokens for reply in replies),
            collect_s=round(collected - started, 1),
            elapsed_s=round(time.monotonic() - started, 1),
        )
        return report

    async def translate(self, report: UpdateReport, language: str) -> UpdateReport:
        """Write a finished report in another language without changing its facts.

        Raises:
            FoundryAgentError: The writer did not answer.
            ValueError: The translation does not match the structure of the original.
        """
        if language == report.language:
            return report

        async def review(answer: str) -> str:
            return translation_problems(report, answer, language)

        reply = await self._agents.invoke(
            "writer",
            translation_request(report, language),
            review=review,
            trace_id=report.trace_id,
        )
        draft = _parse(Draft, reply, "writer", report.trace_id)
        translated = apply_translation(report, draft, language)
        return (await self._edit(translated, report.trace_id))[0]

    async def narrow(self, report: UpdateReport, scope: AnalysisScope) -> UpdateReport:
        """Restrict a finished report to the resources inside a scope."""
        return await narrow_report(report, scope, self._graph)

    async def rate_for_role(
        self, reports: Sequence[UpdateReport], subscriber: Subscriber
    ) -> dict[str, RoleFit]:
        """Judge in one request per batch how much each update matters to a role.

        Returns:
            Ratings by update id; empty when the subscriber states no responsibility.
        """
        if not subscriber.role and not subscriber.focus_services:
            return {}
        ratings: dict[str, RoleFit] = {}
        for start in range(0, len(reports), RATED_UPDATES_PER_REQUEST):
            batch = reports[start : start + RATED_UPDATES_PER_REQUEST]
            items = [
                {
                    "id": str(index),
                    "title": report.headline,
                    "summary": report.summary,
                    "environment": report.environment,
                    "actions": [action.task for action in report.actions],
                }
                for index, report in enumerate(batch)
            ]
            reply = await self._agents.invoke(
                "reviewer",
                "## Task\nRate how relevant each update is for the person described below.\n"
                'Answer with the JSON object {"ratings": [{"id": "0", "level": "high|medium|low", '
                '"note": "..."}]} and one entry per update. note tells this person in one short '
                f"sentence in {get_language(subscriber.language).english_name} what the update "
                "means for their work: what has to be done, what is worth checking, or what has "
                "become possible. Write a single thought in the style of a technical blog, in "
                "written rather than spoken language, and neither a command nor a string of nouns. "
                "Leave it empty for low.\n\n"
                f"## Person\nResponsibility: {subscriber.role or 'not stated'}\n"
                f"Services of interest: {', '.join(subscriber.focus_services) or 'not stated'}\n\n"
                f"## Updates\n{json.dumps(items, ensure_ascii=False)}",
            )
            for entry in _json_object(reply.text).get("ratings") or []:
                try:
                    report = batch[int(entry["id"])]
                    ratings[report.update_id] = RoleFit(
                        level=entry["level"], note=str(entry.get("note") or "")
                    )
                except (KeyError, IndexError, TypeError, ValueError):
                    logger.warning("role_rating_ignored", entry=str(entry)[:200])
        return ratings

    async def _configured_organization(self) -> str:
        return (self.settings.organization_profile or "").strip()

    async def _collect_documents(self, update: AzureUpdate) -> DocumentLibrary:
        if not update.learn_more_links:
            await AzureUpdateParser().fetch_update_detail(update)
        library = DocumentLibrary(self._learn)
        if not update.detail_description:
            library.gaps.append("The full announcement; only its summary from the feed is known.")
        await library.open(update)
        return library

    async def _illustrate(
        self, desk: IllustrationDesk, trace_id: str
    ) -> tuple[UpdateReport, list[AgentReply]]:
        """Add pictures that passed the checks and an independent comparison with the sources.

        An article is published without pictures when this step fails.
        """
        corrected: list[str] = []
        replies: list[AgentReply] = []
        approved = ""

        async def misstatements(answer: Illustrations, only_false: bool) -> dict[int, str]:
            request = desk.fact_check_request(answer)
            if not request:
                return {}
            verdict = await self._agents.invoke("reviewer", request, trace_id=trace_id)
            replies.append(verdict)
            return desk.misstatements(answer, _json_object(verdict.text), only_false=only_false)

        async def review(text: str) -> str:
            nonlocal approved
            try:
                answer = Illustrations.model_validate_json(text)
            except ValidationError:
                return ""  # reported when the final answer is read
            problems = desk.find_problems(answer)
            if not problems:
                errors = await misstatements(answer, only_false=bool(corrected))
                problems = [f"Picture {number}: {error}" for number, error in errors.items()]
            if not problems:
                approved = text.strip()
            corrected.extend(problems)
            return desk.correction(problems)

        try:
            reply = await self._agents.invoke(
                "illustrator",
                desk.request(),
                review=review,
                corrections=PICTURE_CORRECTIONS,
                trace_id=trace_id,
            )
            replies.append(reply)
            answer = _parse(Illustrations, reply, "illustrator", trace_id)
            errors = {} if reply.text == approved else await misstatements(answer, only_false=True)
            report, dropped = desk.illustrate(answer, errors)
        except Exception as exc:
            logger.warning(
                "illustration_failed", error_type=type(exc).__name__, error=str(exc)[:300]
            )
            return desk.report, replies
        logger.info(
            "article_illustrated",
            figures=len(report.figures),
            corrected=corrected,
            dropped=dropped,
            requests=reply.requests,
            elapsed_s=reply.elapsed_s,
        )
        return report, replies

    async def _edit(
        self, report: UpdateReport, trace_id: str
    ) -> tuple[UpdateReport, list[AgentReply]]:
        """Have an editor judge every sentence and take over the rewrites that change no fact.

        The article is published as it was written when this step fails.
        """
        desk = CopyDesk(report)
        try:
            reply = await self._agents.invoke("editor", desk.request(), trace_id=trace_id)
            edited, review = desk.edit(reply.text)
        except Exception as exc:
            logger.warning(
                "language_review_failed", error_type=type(exc).__name__, error=str(exc)[:300]
            )
            return report, []
        logger.info(
            "language_reviewed",
            language=report.language,
            score=review.score,
            major=review.major,
            minor=review.minor,
            categories=review.categories,
            rewritten=review.rewritten,
            refused=review.refused,
            elapsed_s=reply.elapsed_s,
        )
        return edited, [reply]

    async def _review_commands(
        self, report: UpdateReport, documents: list[Document], trace_id: str
    ) -> UpdateReport:
        """Withhold every command that an independent review does not confirm."""
        if not any(action.command for action in report.actions):
            return report

        async def review(index: int) -> bool:
            action = report.actions[index]
            source = next((item for item in documents if item.url == action.reference_url), None)
            resources = [
                resource.model_dump()
                for group in report.impact_groups
                if group.id in action.targets
                for resource in group.resources[:5]
            ]
            try:
                reply = await self._agents.invoke(
                    "reviewer",
                    "## Task\nReview the command of the action below. Answer with the JSON object "
                    '{"approved": true or false, "reason": "..."}.\n\n'
                    f"## Action\n{action.model_dump_json()}\n\n"
                    f"## Target resources\n{json.dumps(resources, ensure_ascii=False)}\n\n"
                    "## Documentation\n"
                    + (source.content[:60_000] if source else "No document was named."),
                    trace_id=trace_id,
                )
                verdict = _json_object(reply.text)
            except FoundryAgentError as exc:
                verdict = {"approved": False, "reason": str(exc)}
            approved = verdict.get("approved") is True
            logger.info(
                "command_reviewed", approved=approved, reason=str(verdict.get("reason"))[:300]
            )
            return approved

        reviewed = [index for index, action in enumerate(report.actions) if action.command]
        verdicts = await asyncio.gather(*(review(index) for index in reviewed))
        actions = list(report.actions)
        for index, approved in zip(reviewed, verdicts):
            if not approved:
                actions[index] = actions[index].model_copy(
                    update={"command": "", "command_withheld": True}
                )
        return report.model_copy(update={"actions": actions})


def _parse(model: type[Answer], reply: AgentReply, role: str, trace_id: str) -> Answer:
    try:
        return model.model_validate_json(reply.text)
    except ValidationError as exc:
        raise FoundryAgentError(
            f"The {role} agent returned an answer outside its schema: {str(exc)[:200]}",
            trace_id=trace_id,
        ) from exc


def _json_object(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}
