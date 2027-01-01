"""Publication and invocation of the Prompt Agents in the Microsoft Foundry project.

The model, instructions, tools, and answer schema belong to an agent version and cannot be
changed by a request. The first call of each role therefore publishes the definition of this
application version when the project does not hold it yet, and every call names that version.

Requests are stateless (``store=False``): the tool loop replays its own history, so no
conversation holding environment data is left behind in the project.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from structlog import get_logger

from src.agent.definitions import agent_definition, agent_name, differences, model_deployment
from src.agent.telemetry import traced_span
from src.config import Settings, get_azure_credential

logger = get_logger()

# 분당 토큰 한도(429)는 최대 1분 안에 풀리므로 그만큼 기다릴 수 있게 재시도한다.
MAX_REQUEST_RETRIES = 10
MAX_PUBLISH_ATTEMPTS = 4
CORRECTION_ROUNDS = 4
ToolCaller = Callable[[str, str], Awaitable[str]]
AnswerReview = Callable[[str], Awaitable[str]]


class FoundryAgentError(RuntimeError):
    """A Prompt Agent call that did not produce a completed answer."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        request_id: str = "",
        trace_id: str = "",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.request_id = request_id
        self.trace_id = trace_id


@dataclass(frozen=True)
class AgentReply:
    """Answer text and usage summed over every round of one invocation."""

    text: str
    requests: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    elapsed_s: float


class FoundryAgents:
    """Runs the project's Prompt Agents by role through the Responses API."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._client: Any = None
        self._project: Any = None
        self._versions: dict[str, str] = {}
        self._lock = threading.RLock()

    def _open(self) -> Any:
        with self._lock:
            if self._project is None:
                from azure.ai.projects import AIProjectClient

                endpoint = self._settings.foundry_project_endpoint
                if not endpoint:
                    raise FoundryAgentError("FOUNDRY_PROJECT_ENDPOINT is not configured")
                self._project = AIProjectClient(
                    endpoint=endpoint, credential=get_azure_credential()
                )
                self._client = self._project.get_openai_client(
                    max_retries=MAX_REQUEST_RETRIES,
                    timeout=self._settings.foundry_agent_timeout_s,
                )
            return self._project

    def publish(self, role: str) -> tuple[str, list[str]]:
        """Bring the agent of a role to the definition of this application version.

        Returns:
            The version to call and the parts that had to be published anew.
        """
        from azure.core.exceptions import HttpResponseError, ResourceNotFoundError

        project = self._open()
        name = agent_name(role)
        expected = agent_definition(role, model_deployment(role, self._settings))
        for attempt in range(1, MAX_PUBLISH_ATTEMPTS + 1):
            try:
                latest = project.agents.get(name).versions.latest
                changed = differences(expected, latest.definition.as_dict())
            except ResourceNotFoundError:
                changed = differences(expected, None)
            if not changed:
                break
            try:
                latest = project.agents.create_version(name, body={"definition": expected})
            except HttpResponseError as exc:
                # 웹 앱과 WebJob이 함께 게시하면 한쪽이 거절된다. 먼저 게시된 버전을 다시 비교한다.
                if exc.status_code not in (409, 412) or attempt == MAX_PUBLISH_ATTEMPTS:
                    raise
                time.sleep(attempt)
                continue
            logger.info(
                "foundry_agent_published",
                role=role,
                agent=name,
                version=latest.version,
                model=expected["model"],
                changed=changed,
            )
            break
        return str(latest.version), changed

    def _respond(self, role: str, request: dict[str, Any]) -> Any:
        with self._lock:
            if role not in self._versions:
                self._versions[role], _ = self.publish(role)
        reference = {
            "name": agent_name(role),
            "version": self._versions[role],
            "type": "agent_reference",
        }
        return self._client.responses.create(**request, extra_body={"agent_reference": reference})

    async def invoke(
        self,
        role: str,
        prompt: str,
        *,
        call_tool: Optional[ToolCaller] = None,
        max_tool_rounds: int = 0,
        review: Optional[AnswerReview] = None,
        corrections: int = 1,
        trace_id: str = "",
    ) -> AgentReply:
        """Run one agent to completion, executing the function tools it asks for.

        Args:
            role: One of ``AGENT_ROLES``.
            prompt: Request text. Standing instructions already live in the agent version.
            call_tool: Executes one function call and returns its text output. It reports
                failures as text so the model can correct its own arguments.
            max_tool_rounds: Rounds after which the agent has to answer without more tools.
            review: Checks the answer and returns what is wrong with it, or an empty string. The
                agent can then correct its answer, with a few more rounds of tools.
            corrections: How often it may do so.
            trace_id: Correlates every request of one analysis in the logs.

        Raises:
            FoundryAgentError: The agent did not complete its answer.
        """
        name = agent_name(role)
        started = time.monotonic()
        history: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        totals = {"input": 0, "cached": 0, "output": 0}
        requests = 0

        with traced_span("foundry_agent", agent=name, role=role, trace_id=trace_id):
            while True:
                request: dict[str, Any] = {"input": history, "store": False}
                if call_tool is None or requests >= max_tool_rounds:
                    request["tool_choice"] = "none"
                response = await self._create(role, request, trace_id)
                requests += 1
                usage = getattr(response, "usage", None)
                if usage is not None:
                    details = getattr(usage, "input_tokens_details", None)
                    totals["input"] += usage.input_tokens or 0
                    totals["output"] += usage.output_tokens or 0
                    totals["cached"] += getattr(details, "cached_tokens", 0) or 0

                calls = [item for item in response.output or [] if item.type == "function_call"]
                if not calls or call_tool is None:
                    correction = ""
                    if review and corrections > 0:
                        correction = await review(response.output_text or "")
                    if not correction:
                        break
                    corrections -= 1
                    max_tool_rounds = requests + CORRECTION_ROUNDS
                    history.extend(item.model_dump(exclude_none=True) for item in response.output)
                    history.append({"role": "user", "content": correction})
                    continue
                outputs = await asyncio.gather(
                    *(call_tool(item.name, item.arguments) for item in calls)
                )
                history.extend(item.model_dump(exclude_none=True) for item in response.output)
                history.extend(
                    {"type": "function_call_output", "call_id": item.call_id, "output": output}
                    for item, output in zip(calls, outputs)
                )

        text = (response.output_text or "").strip()
        reply = AgentReply(
            text=text,
            requests=requests,
            input_tokens=totals["input"],
            cached_tokens=totals["cached"],
            output_tokens=totals["output"],
            elapsed_s=round(time.monotonic() - started, 1),
        )
        logger.info(
            "foundry_agent_completed",
            trace_id=trace_id,
            role=role,
            agent=name,
            model=getattr(response, "model", ""),
            status=response.status,
            requests=requests,
            input_tokens=reply.input_tokens,
            cached_tokens=reply.cached_tokens,
            output_tokens=reply.output_tokens,
            elapsed_s=reply.elapsed_s,
        )
        if response.status != "completed" or not text:
            reason = getattr(getattr(response, "incomplete_details", None), "reason", "") or ""
            error = getattr(getattr(response, "error", None), "message", "") or ""
            raise FoundryAgentError(
                f"Foundry agent '{name}' ended with status '{response.status}'"
                f"{f' ({reason})' if reason else ''}{f': {error}' if error else ''}",
                trace_id=trace_id,
            )
        return reply

    async def _create(self, role: str, request: dict[str, Any], trace_id: str) -> Any:
        name = agent_name(role)
        try:
            return await asyncio.to_thread(self._respond, role, request)
        except FoundryAgentError:
            raise
        except Exception as exc:
            if getattr(exc, "status_code", None) == 404:
                self._versions.pop(role, None)  # deleted in the portal; publish it again
            logger.warning(
                "foundry_agent_failed",
                trace_id=trace_id,
                agent=name,
                error_type=type(exc).__name__,
                status_code=getattr(exc, "status_code", None),
                request_id=getattr(exc, "request_id", "") or "",
                error=str(exc)[:300],
            )
            raise FoundryAgentError(
                f"Foundry agent '{name}' request failed: {type(exc).__name__}: {str(exc)[:300]}",
                status_code=getattr(exc, "status_code", None),
                request_id=getattr(exc, "request_id", "") or "",
                trace_id=trace_id,
            ) from exc

    async def close(self) -> None:
        """Release the HTTP connections of the project client."""
        for client in (self._client, self._project):
            if client is not None:
                await asyncio.to_thread(client.close)
        self._client = self._project = None
        self._versions.clear()
