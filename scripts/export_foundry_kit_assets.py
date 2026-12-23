"""Export standalone Foundry Prompt Agent definitions and Hosted Agent source zip for the KT kit.

Generates:
  1. ``foundry-prompt-agents.json`` — canonical ``PromptAgentDefinition`` payloads for all 5
     specialist roles (including both ``managed_mcp`` and ``hosted`` variants for ``coordinator``)
     with ``"__MODEL__"`` placeholder substituted at deploy time.
  2. ``azbrief-hosted-source.zip`` — clean Hosted Agent source archive (``hosted_agent_main.py``,
     ``pyproject.toml``, ``requirements.txt``, ``README.md``, ``LICENSE``, ``src/**``) ready for
     Foundry ``remote_build`` upload without needing ``git``, ``.venv``, or ``azd`` on the deployer host.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from azure.ai.projects.models import PromptAgentDefinition  # noqa: E402
from scripts import package_appservice  # noqa: E402
from scripts import provision_foundry_agents as pfa  # noqa: E402
from src.config import get_settings  # noqa: E402

ROSTER = (
    ("azbrief-coordinator", "coordinator"),
    ("azbrief-resource-graph", "resource_graph"),
    ("azbrief-azure-api", "azure_api"),
    ("azbrief-report-writer", "report_writer"),
    ("azbrief-quality-reviewer", "quality_reviewer"),
)


def _serialize_role_definition(role: str, learn_transport: str = "managed_mcp") -> dict[str, Any]:
    prev = os.environ.get("FOUNDRY_COORDINATOR_LEARN_TRANSPORT")
    try:
        os.environ["FOUNDRY_COORDINATOR_LEARN_TRANSPORT"] = learn_transport
        get_settings.cache_clear()
        instructions = pfa.agent_instructions(role)
        tools = [
            *pfa._managed_server_tools(role),
            *pfa._managed_function_tools().get(role, ()),
        ]
        text_opts = pfa.build_specialist_text_options(role)
        kwargs: dict[str, Any] = {
            "model": "__AZBRIEF_MODEL__",
            "instructions": instructions,
            "tools": tools,
        }
        if text_opts is not None:
            kwargs["text"] = text_opts
        definition = PromptAgentDefinition(**kwargs)
        return definition.as_dict()
    finally:
        if prev is None:
            os.environ.pop("FOUNDRY_COORDINATOR_LEARN_TRANSPORT", None)
        else:
            os.environ["FOUNDRY_COORDINATOR_LEARN_TRANSPORT"] = prev
        get_settings.cache_clear()


def build_prompt_agents_bundle() -> dict[str, Any]:
    """Return the complete standalone Prompt Agent definition bundle."""
    agents: list[dict[str, Any]] = []
    for default_name, role in ROSTER:
        managed_def = _serialize_role_definition(role, "managed_mcp")
        entry: dict[str, Any] = {
            "default_name": default_name,
            "role": role,
            "serialized_body": json.dumps(
                {"definition": managed_def}, ensure_ascii=False, separators=(",", ":")
            ),
        }
        if role == "coordinator":
            hosted_def = _serialize_role_definition(role, "hosted")
            entry["serialized_body_hosted_learn"] = json.dumps(
                {"definition": hosted_def}, ensure_ascii=False, separators=(",", ":")
            )
        agents.append(entry)
    return {
        "schema_version": 1,
        "hosted_agent": {
            "default_name": "azbrief-analysis-hosted",
            "cpu": "1",
            "memory": "2Gi",
            "runtime": "python_3_13",
            "entry_point": ["hosted_agent_main.py"],
            "dependency_resolution": "remote_build",
            "protocols": [{"protocol": "responses", "version": "2.0.0"}],
        },
        "prompt_agents": agents,
    }


def build_hosted_source_zip(output_zip: Path) -> str:
    """Build deterministic Hosted Agent code zip and return its SHA-256 hex digest."""
    entries: dict[str, bytes] = {}
    root_files = (
        "hosted_agent_main.py",
        "pyproject.toml",
        "requirements.txt",
        "README.md",
        "LICENSE",
    )
    for rel_name in root_files:
        file_path = REPO_ROOT / rel_name
        if file_path.is_file():
            entries[rel_name] = file_path.read_bytes()

    for path in package_appservice._iter_files(REPO_ROOT / "src"):
        rel_posix = path.relative_to(REPO_ROOT).as_posix()
        entries[rel_posix] = package_appservice._normalize_text(path, path.read_bytes())

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries):
            payload = entries[name]
            info = zipfile.ZipInfo(name, date_time=package_appservice._content_date_time(payload))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100644) << 16
            archive.writestr(info, payload)
    return hashlib.sha256(output_zip.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prompt-json",
        type=Path,
        required=True,
        help="Output path for foundry-prompt-agents.json",
    )
    parser.add_argument(
        "--hosted-zip",
        type=Path,
        required=True,
        help="Output path for azbrief-hosted-source.zip",
    )
    args = parser.parse_args()

    os.environ["AZBRIEF_SKIP_DOTENV"] = "1"
    bundle = build_prompt_agents_bundle()
    args.prompt_json.parent.mkdir(parents=True, exist_ok=True)
    args.prompt_json.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    digest = build_hosted_source_zip(args.hosted_zip)
    print(f"Exported {args.prompt_json} ({len(bundle['prompt_agents'])} prompt agents)")
    print(f"Exported {args.hosted_zip} (sha256={digest})")


if __name__ == "__main__":
    main()
