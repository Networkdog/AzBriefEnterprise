"""Calls to the Prompt Agents: stateless tool loop, clear failures, and matching definitions."""

import json
from types import SimpleNamespace

import pytest
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

from src.agent.definitions import AGENT_ROLES, agent_definition, differences
from src.agent.foundry import FoundryAgentError, FoundryAgents
from src.config import get_settings


class _Item(SimpleNamespace):
    def model_dump(self, exclude_none: bool = True) -> dict:
        return dict(self.__dict__)


def _response(text: str = "", calls: tuple = (), status: str = "completed", **extra):
    output = [
        _Item(type="function_call", name=name, arguments=arguments, call_id=f"c{number}")
        for number, (name, arguments) in enumerate(calls)
    ]
    usage = SimpleNamespace(
        input_tokens=100, output_tokens=10, input_tokens_details=SimpleNamespace(cached_tokens=60)
    )
    values = dict(output=output, output_text=text, status=status, usage=usage, model="gpt-6-luna")
    return SimpleNamespace(**{**values, **extra})


class _Project:
    """Agent store of a Foundry project."""

    def __init__(self) -> None:
        self.definitions: dict[str, list[dict]] = {}
        self.reads = 0
        self.agents = self

    def _version(self, name: str) -> SimpleNamespace:
        history = self.definitions[name]
        definition = SimpleNamespace(as_dict=lambda: history[-1])
        return SimpleNamespace(version=str(len(history)), definition=definition)

    def get(self, name: str) -> SimpleNamespace:
        self.reads += 1
        if name not in self.definitions:
            raise ResourceNotFoundError("no such agent")
        return SimpleNamespace(versions=SimpleNamespace(latest=self._version(name)))

    def create_version(self, name: str, body: dict) -> SimpleNamespace:
        self.definitions.setdefault(name, []).append(body["definition"])
        return self._version(name)


@pytest.fixture
def agents(monkeypatch):
    """Client whose Responses endpoint answers from a list."""
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    get_settings.cache_clear()

    def build(*answers):
        queue, requests = list(answers), []

        def create(**request):
            requests.append({**request, "input": list(request["input"])})
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        client = FoundryAgents(get_settings())
        client._project = _Project()
        client._client = SimpleNamespace(responses=SimpleNamespace(create=create))
        return client, requests

    return build


@pytest.mark.asyncio
async def test_the_first_call_publishes_what_the_project_lacks_and_names_that_version(
    agents,
) -> None:
    client, requests = agents(*[_response("ok") for _ in range(4)])
    outdated = {**agent_definition("writer", "gpt-6-luna"), "instructions": "older"}
    client._project.definitions["azbrief-writer"] = [outdated]

    await client.invoke("researcher", "go")
    await client.invoke("writer", "go")
    await client.invoke("writer", "go again")

    references = [request["extra_body"]["agent_reference"] for request in requests]
    assert [(item["name"], item["version"]) for item in references] == [
        ("azbrief-researcher", "1"),
        ("azbrief-writer", "2"),
        ("azbrief-writer", "2"),
    ]
    assert client._project.reads == 2
    published = client._project.definitions["azbrief-writer"][-1]
    assert differences(agent_definition("writer", "gpt-6-luna"), published) == []
    assert client.publish("writer") == ("2", [])


def test_the_agents_that_write_can_run_on_another_model(agents) -> None:
    client, _ = agents()
    client._settings = client._settings.model_copy(
        update={"foundry_writing_model_deployment": "larger"}
    )
    for role in AGENT_ROLES:
        client.publish(role)
    models = {name: versions[-1]["model"] for name, versions in client._project.definitions.items()}
    assert {name for name, model in models.items() if model == "larger"} == {
        "azbrief-writer",
        "azbrief-editor",
    }


def test_a_version_that_another_process_published_meanwhile_is_used(agents, monkeypatch) -> None:
    monkeypatch.setattr("src.agent.foundry.time.sleep", lambda _: None)
    client, _ = agents()
    project = client._project

    def lose_the_race(name: str, body: dict) -> None:
        project.definitions[name] = [{**body["definition"], "instructions": "older"}] * 2
        project.definitions[name].append(body["definition"])
        conflict = ResourceExistsError("modified concurrently")
        conflict.status_code = 409
        raise conflict

    monkeypatch.setattr(project, "create_version", lose_the_race)
    assert client.publish("writer") == ("3", [])

    def always_refused(name: str, body: dict) -> None:
        project.definitions.clear()
        lose_the_race("another-agent", body)

    monkeypatch.setattr(project, "create_version", always_refused)
    project.definitions.clear()
    with pytest.raises(ResourceExistsError):
        client.publish("writer")


@pytest.mark.asyncio
async def test_an_answer_with_problems_is_corrected_once_with_further_tools(agents) -> None:
    lookup = _response(calls=(("lookup", "{}"),))
    client, requests = agents(_response("draft"), lookup, _response("final"))
    reviewed: list[str] = []

    async def review(text: str) -> str:
        reviewed.append(text)
        return "One group is empty."

    async def call_tool(name: str, arguments: str) -> str:
        return "found"

    reply = await client.invoke("researcher", "go", call_tool=call_tool, review=review)

    assert (reply.text, reply.requests, reviewed) == ("final", 3, ["draft"])
    assert requests[1]["input"][-1] == {"role": "user", "content": "One group is empty."}
    assert "tool_choice" not in requests[1]
    assert requests[2]["input"][-1]["output"] == "found"


@pytest.mark.asyncio
async def test_a_caller_decides_how_often_an_answer_is_corrected(agents) -> None:
    client, requests = agents(*(_response(f"draft {number}") for number in range(1, 5)))
    reviewed: list[str] = []

    async def review(text: str) -> str:
        reviewed.append(text)
        return "Still wrong."

    reply = await client.invoke("illustrator", "go", review=review, corrections=2)
    assert (reply.text, reviewed) == ("draft 3", ["draft 1", "draft 2"])
    assert all(request["tool_choice"] == "none" for request in requests)


@pytest.mark.asyncio
async def test_an_agent_deleted_during_the_run_is_published_again(agents) -> None:
    missing = ResourceNotFoundError("gone")
    missing.status_code = 404
    client, requests = agents(_response("ok"), missing, _response("ok"))
    await client.invoke("writer", "go")
    client._project.definitions.clear()

    with pytest.raises(FoundryAgentError) as caught:
        await client.invoke("writer", "go")
    assert caught.value.status_code == 404

    await client.invoke("writer", "go")
    assert "azbrief-writer" in client._project.definitions


@pytest.mark.asyncio
async def test_the_tool_loop_replays_its_history_without_stored_state(agents) -> None:
    client, requests = agents(
        _response(calls=(("query_resources", "{}"), ("search_docs", "{}"))), _response("done")
    )

    async def call_tool(name: str, arguments: str) -> str:
        return f"result of {name}"

    reply = await client.invoke("researcher", "go", call_tool=call_tool, max_tool_rounds=3)

    assert (reply.text, reply.requests) == ("done", 2)
    assert (reply.input_tokens, reply.cached_tokens, reply.output_tokens) == (200, 120, 20)
    assert all(request["store"] is False for request in requests)
    assert requests[0]["extra_body"]["agent_reference"]["name"] == "azbrief-researcher"
    history = requests[1]["input"]
    assert [item.get("type") for item in history[1:]] == [
        "function_call",
        "function_call",
        "function_call_output",
        "function_call_output",
    ]
    assert history[-1] == {
        "type": "function_call_output",
        "call_id": "c1",
        "output": "result of search_docs",
    }


@pytest.mark.asyncio
async def test_tools_are_closed_after_the_last_round(agents) -> None:
    client, requests = agents(_response(calls=(("search_docs", "{}"),)), _response("final"))

    async def call_tool(name: str, arguments: str) -> str:
        return "x"

    await client.invoke("researcher", "go", call_tool=call_tool, max_tool_rounds=1)
    assert "tool_choice" not in requests[0]
    assert requests[1]["tool_choice"] == "none"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            _response(
                status="incomplete",
                incomplete_details=SimpleNamespace(reason="max_output_tokens"),
            ),
            "status 'incomplete' (max_output_tokens)",
        ),
        (_response(""), "ended with status 'completed'"),
        (ConnectionError("no route"), "ConnectionError: no route"),
    ],
)
async def test_an_unusable_answer_is_an_error_with_its_cause(agents, answer, message) -> None:
    client, _ = agents(answer)
    with pytest.raises(FoundryAgentError) as caught:
        await client.invoke("writer", "go", trace_id="t1")
    assert message in str(caught.value)
    assert caught.value.trace_id == "t1"


def test_definitions_hold_schema_tools_and_nothing_that_drifts() -> None:
    researcher = agent_definition("researcher", "gpt-6-luna")
    assert {tool["name"] for tool in researcher["tools"]} == {
        "read_documents",
        "search_docs",
        "query_resources",
        "sample_schema",
        "read_arm",
        "region_support",
        "actual_cost",
    }
    assert "tools" not in agent_definition("writer", "gpt-6-luna")

    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for value in node.values():
                yield from objects(value)
        elif isinstance(node, list):
            for value in node:
                yield from objects(value)

    def references(node):
        if isinstance(node, dict):
            if "$ref" in node:
                yield node
            for value in node.values():
                yield from references(value)
        elif isinstance(node, list):
            for value in node:
                yield from references(value)

    for role in AGENT_ROLES:
        definition = agent_definition(role, "gpt-6-luna")
        assert differences(definition, json.loads(json.dumps(definition))) == []
        # The service accepts no other key beside a reference.
        for reference in references(definition["text"]):
            assert list(reference) == ["$ref"]
        # 엄격한 스키마는 모든 속성이 필수이고 다른 속성을 허용하지 않아야 한다.
        for schema in objects([definition["text"], definition.get("tools", [])]):
            if "properties" in schema:
                assert schema["additionalProperties"] is False
                assert schema["required"] == list(schema["properties"])


def test_a_published_version_that_differs_is_reported_by_part() -> None:
    expected = agent_definition("researcher", "gpt-6-luna")
    published = {**expected, "model": "gpt-5", "tools": expected["tools"][:-1]}
    assert differences(expected, published) == ["model", "tools"]
    assert differences(expected, None) == ["not published"]
