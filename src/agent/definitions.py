"""Definitions of the five Prompt Agents as they are published to Foundry.

An agent version holds the model, the standing instructions, the function tools, and the output
schema. ``FoundryAgents`` publishes a definition that differs from the project before calling the
agent; edits made in the portal are therefore replaced.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel

from src.agent.editing import Verdicts
from src.agent.illustrating import Illustrations
from src.agent.instructions import AGENT_INSTRUCTIONS
from src.agent.models import strict_schema
from src.agent.research import RESEARCH_TOOLS, ResearchNotes
from src.agent.writing import Draft
from src.config import Settings

AGENT_ROLES = ("researcher", "writer", "illustrator", "reviewer", "editor")
WRITING_ROLES = ("writer", "editor")
REASONING_EFFORT = {
    "researcher": "low",
    "writer": "medium",
    "illustrator": "medium",
    "reviewer": "medium",
    "editor": "medium",
}
ANSWERS: dict[str, type[BaseModel]] = {
    "researcher": ResearchNotes,
    "writer": Draft,
    "illustrator": Illustrations,
    "editor": Verdicts,
}


def agent_name(role: str) -> str:
    """Name of a role's agent in the Foundry project."""
    return f"azbrief-{role}"


def model_deployment(role: str, settings: Settings) -> str:
    """Model deployment that an agent runs on."""
    writing = settings.foundry_writing_model_deployment.strip()
    return writing if writing and role in WRITING_ROLES else settings.foundry_model_deployment


def agent_definition(role: str, model: str) -> dict[str, Any]:
    """Complete definition of one agent as sent to the Foundry data plane.

    The reviewer answers different questions, so its format is a plain JSON object. The service
    rejects such a request unless its input contains the word JSON; every task has to name it.
    """
    definition: dict[str, Any] = {
        "kind": "prompt",
        "model": model,
        "instructions": AGENT_INSTRUCTIONS[role],
        "reasoning": {"effort": REASONING_EFFORT[role]},
        "text": {"format": {"type": "json_object"}},
    }
    answer = ANSWERS.get(role)
    if answer is not None:
        definition["text"] = {
            "format": {
                "type": "json_schema",
                "name": answer.__name__,
                "schema": strict_schema(answer),
                "strict": True,
            }
        }
    if role == "researcher":
        definition["tools"] = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": strict_schema(tool.arguments),
                "strict": True,
            }
            for tool in RESEARCH_TOOLS
        ]
    return definition


def differences(expected: dict[str, Any], published: Optional[dict[str, Any]]) -> list[str]:
    """Names of the definition parts that differ from the published version."""
    if published is None:
        return ["not published"]

    def comparable(definition: dict[str, Any], key: str) -> Any:
        value = definition.get(key)
        if key == "reasoning":
            return (value or {}).get("effort")
        if key == "text":
            layout = (value or {}).get("format") or {}
            return layout.get("type"), layout.get("schema")
        if key == "tools":
            return [
                (tool.get("name"), tool.get("description"), tool.get("parameters"))
                for tool in value or []
            ]
        return value

    return [
        key
        for key in ("model", "instructions", "reasoning", "text", "tools")
        if comparable(expected, key) != comparable(published, key)
    ]
