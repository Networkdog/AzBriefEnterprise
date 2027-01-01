"""Run the explainer pipeline from a developer machine.

    python -m scripts.test_local list -n 20
    python -m scripts.test_local environment
    python -m scripts.test_local analyze --latest 3
    python -m scripts.test_local analyze --id 568586 582748 --judge
    python -m scripts.test_local analyze --from 2026-12-14 --to 2026-12-20
    python -m scripts.test_local analyze --id 568586 --environment enterprise
    python -m scripts.test_local language out/before out/after --judge-model gpt-6.3-astra

``analyze`` writes every report as JSON and all of them as one digest page. It never sends mail
and leaves the Archive and the schedule checkpoint alone. ``--environment retail|enterprise``
replaces the signed-in tenant with an invented company, the latter with 720 subscriptions and
100,000 resources. ``--judge`` lets the reviewer agent score each article against the goals and
the editor its language. ``language`` scores the language of reports that were written before.
``--judge-model`` names another deployment of the project for the language: a model overlooks
more in its own texts than a larger one does.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from src.agent.analyzer import UpdateAnalyzer
from src.agent.definitions import agent_definition
from src.agent.editing import CopyDesk, LanguageReview
from src.agent.environment import describe_environment
from src.agent.foundry import AgentReply, FoundryAgents
from src.agent.models import UpdateReport
from src.config import Settings, get_settings
from src.email.digest import DigestItem, build_digest
from src.logging_config import setup_logging
from src.rss.parser import AzureUpdate, AzureUpdateParser
from src.services.resource_graph import ResourceGraphService

CRITERIA = {
    "accuracy": "Every statement, number, date, limit and resource name is supported by the "
    "material, and no condition that would change a decision is missing or distorted. (Third-party "
    "or 3P customers in an announcement are simply all Azure customers.)",
    "newcomer": "Someone who knows Azure basics such as virtual networks, VMs, private endpoints "
    "and PaaS, but has never used this service, understands what it does, how this was handled "
    "before, and what is different now.",
    "insight": "The environment section interprets how the resources are configured and what "
    "follows for them instead of counting them, or says briefly why nothing relates.",
    "figure": "The figures are correct and explain what is hard to say in words. In a scene, state "
    "existing is drawn gray, new blue, and limited violet. A missing figure is fine only when the "
    "change is a single fact.",
    "focus": "The article follows one idea, takes one to two minutes, and reads as if an "
    "experienced engineer had written it in its language.",
    "action": "Actions exist exactly when something has to be done, with concrete steps and the "
    "official deadline. Advice about an optional feature belongs in the text and needs no steps.",
}


class RecordingAgents(FoundryAgents):
    """Keeps the writer's sources so that a judge sees the same ones."""

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.sources: dict[str, str] = {}

    async def invoke(self, role: str, prompt: str, **options: Any) -> AgentReply:
        """Remember the first request of the writer for each analysis."""
        if role == "writer":
            self.sources.setdefault(options.get("trace_id", ""), prompt)
        return await super().invoke(role, prompt, **options)

    async def judge(self, report: UpdateReport) -> dict[str, dict[str, Any]]:
        """Score one article from 1 to 5 against each criterion."""
        article = report.model_dump_json(
            exclude={"impact_groups": {"__all__": {"resources", "subscriptions", "kql"}}}
        )
        criteria = "\n".join(f"- {name}: {text}" for name, text in CRITERIA.items())
        reply = await super().invoke(
            "reviewer",
            "## Task\nScore the article below against each criterion from 1 to 5. Be strict: 5 "
            "means that a demanding editor would publish it unchanged, 3 means acceptable with "
            'visible weaknesses. Answer with JSON: {"<criterion>": {"score": 4, "problem": "..."}} for '
            "every criterion. problem names the most important weakness in one sentence and "
            f"quotes the words concerned; leave it empty for 5.\n\n## Criteria\n{criteria}\n\n"
            f"{self.sources[report.trace_id]}\n\n## Article\n{article}",
            trace_id=report.trace_id,
        )
        return dict(json.loads(reply.text))

    async def read_language(self, report: UpdateReport, deployment: str = "") -> LanguageReview:
        """Have every sentence of a finished article judged, on request by another model."""
        desk = CopyDesk(report)
        if not deployment:
            reply = await super().invoke("editor", desk.request(), trace_id=report.trace_id)
            return desk.read(reply.text)
        editor = agent_definition("editor", deployment)
        response = await asyncio.to_thread(
            self._open().get_openai_client(max_retries=10).responses.create,
            input=desk.request(),
            store=False,
            **{key: editor[key] for key in ("model", "instructions", "reasoning", "text")},
        )
        return desk.read(response.output_text)


def _language_line(review: LanguageReview) -> str:
    return f"{review.score:>5}  major {review.major}, minor {review.minor}"


def _environment(name: str) -> tuple[Optional[ResourceGraphService], str]:
    """Resource Graph and organization profile of an invented company."""
    if name == "tenant":
        return None, ""
    from scripts import sample_environment as sample
    from scripts.offline_graph import OfflineResourceGraph

    if name == "retail":
        return OfflineResourceGraph(sample.sample_tables()), sample.ORGANIZATION
    return OfflineResourceGraph(sample.large_sample_tables()), sample.LARGE_ORGANIZATION


async def _select(arguments: argparse.Namespace) -> list[AzureUpdate]:
    parser = AzureUpdateParser()
    if arguments.id:
        found = await asyncio.gather(*(parser.fetch_update_by_id(item) for item in arguments.id))
        return [update for update in found if update]
    if arguments.url:
        return [await parser.find_update(arguments.url)]
    if arguments.start:
        start = datetime.fromisoformat(arguments.start).replace(tzinfo=timezone.utc)
        end = datetime.fromisoformat(arguments.end or arguments.start).replace(tzinfo=timezone.utc)
        return await parser.get_updates_by_date_range(start, end + timedelta(days=1))
    return (await parser.get_updates())[: arguments.latest or 1]


async def show_updates(count: int) -> None:
    """Print the most recent announcements."""
    for update in (await AzureUpdateParser().get_updates())[:count]:
        published = update.published_date.date().isoformat() if update.published_date else "-"
        print(f"{update.id:>8}  {published}  {update.title}")


async def show_environment(name: str) -> None:
    """Print the environment profile the researcher starts from."""
    graph, _ = _environment(name)
    print(await describe_environment(graph or ResourceGraphService()))


async def analyze(arguments: argparse.Namespace) -> int:
    """Explain the selected updates and return the number of failures."""
    graph, organization = _environment(arguments.environment)
    settings = get_settings()
    if organization:
        settings = settings.model_copy(update={"organization_profile": organization})
    agents = RecordingAgents(settings)
    analyzer = UpdateAnalyzer(settings, agents=agents, graph=graph)
    output: Path = arguments.output
    output.mkdir(parents=True, exist_ok=True)
    slots = asyncio.Semaphore(settings.max_concurrent_analyses)

    async def explain(update: AzureUpdate) -> DigestItem:
        async with slots:
            started = time.monotonic()
            try:
                report = await analyzer.analyze_update(update)
                scores = await agents.judge(report) if arguments.judge else {}
                language = (
                    await agents.read_language(report, arguments.judge_model)
                    if arguments.judge
                    else None
                )
            except Exception as exc:
                print(f"{update.id:>8}  FAILED {type(exc).__name__}: {exc}")
                return DigestItem(update)
        record = {
            "update": update.to_dict(),
            "report": report.model_dump(mode="json"),
            "scores": scores,
            "language": asdict(language) if language else {},
        }
        text = json.dumps(record, ensure_ascii=False, indent=2)
        (output / f"{update.id}.json").write_text(text, encoding="utf-8")
        groups = "+".join(str(group.resource_count) for group in report.impact_groups) or "0"
        print(
            f"{update.id:>8}  {report.relevance.value:<12} resources={groups} "
            f"actions={len(report.actions)} figures={len(report.figures)} "
            f"{report.reading_minutes} min, {time.monotonic() - started:.0f}s  {report.headline}"
        )
        for name, entry in scores.items():
            print(f"            {name:<9} {entry.get('score')}  {entry.get('problem', '')}")
        if language:
            print(f"            language  {_language_line(language)}")
        return DigestItem(update, report)

    try:
        items = await asyncio.gather(*(explain(update) for update in await _select(arguments)))
    finally:
        await analyzer.close()
    if not items:
        print("No update matches the selection.")
        return 1
    today = datetime.now(timezone.utc).date().isoformat()
    digest = build_digest(items, date_range=today, language=settings.report_language)
    page = output / "digest.html"
    page.write_text(digest.standalone_html(), encoding="utf-8")
    print(f"\nWrote {page}")
    return sum(item.report is None for item in items)


async def score_language(folders: list[Path], deployment: str) -> int:
    """Score the language of saved reports; each folder gets its findings in language.json."""
    agents = RecordingAgents(get_settings())
    slots = asyncio.Semaphore(get_settings().max_concurrent_analyses)

    async def read(path: Path) -> tuple[str, UpdateReport, LanguageReview]:
        report = UpdateReport(**json.loads(path.read_text(encoding="utf-8"))["report"])
        async with slots:
            return path.stem, report, await agents.read_language(report, deployment)

    try:
        for folder in folders:
            paths = [path for path in sorted(folder.glob("*.json")) if path.stem != "language"]
            if not paths:
                print(f"\n{folder}: no reports")
                return 2
            reviews = await asyncio.gather(*(read(path) for path in paths))
            print(f"\n{folder}")
            for update_id, report, review in reviews:
                print(f"{update_id:>8}  {_language_line(review)}  {report.headline}")
                for finding in review.findings:
                    if finding["severity"] == "major":
                        print(
                            f"            - {finding['sentence']}\n            + {finding['rewrite']}"
                        )
            mean = sum(review.score for *_, review in reviews) / len(reviews)
            majors = sum(review.major for *_, review in reviews) / len(reviews)
            print(f"    mean  {mean:>5.1f}  major {majors:.1f} per article")
            findings = {update_id: asdict(review) for update_id, _, review in reviews}
            (folder / "language.json").write_text(
                json.dumps(findings, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    finally:
        await agents.close()
    return 0


def main() -> int:
    """Parse the command line and return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="show recent announcements")
    listing.add_argument("-n", "--count", type=int, default=20)
    environments = ("tenant", "retail", "enterprise")
    profile = commands.add_parser("environment", help="show the environment profile")
    profile.add_argument("--environment", choices=environments, default="tenant")
    run = commands.add_parser("analyze", help="write explainers")
    selection = run.add_mutually_exclusive_group()
    selection.add_argument("--latest", type=int, nargs="?", const=1, metavar="N")
    selection.add_argument("--id", nargs="+", action="extend")
    selection.add_argument("--url")
    selection.add_argument("--from", dest="start", metavar="YYYY-MM-DD")
    run.add_argument("--to", dest="end", metavar="YYYY-MM-DD")
    run.add_argument("--environment", choices=environments, default="tenant")
    run.add_argument("--judge", action="store_true", help="score the articles")
    language = commands.add_parser("language", help="score the language of saved reports")
    language.add_argument("folders", nargs="+", type=Path, help="output directories of analyze")
    for command in (run, language):
        command.add_argument("--judge-model", default="", help="deployment that reads the language")
    run.add_argument("--output", type=Path, default=Path("out/reports"))
    arguments = parser.parse_args()

    setup_logging(console_level="ERROR")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    if arguments.command == "list":
        asyncio.run(show_updates(arguments.count))
        return 0
    if arguments.command == "environment":
        asyncio.run(show_environment(arguments.environment))
        return 0
    if arguments.command == "language":
        return asyncio.run(score_language(arguments.folders, arguments.judge_model))
    return asyncio.run(analyze(arguments))


if __name__ == "__main__":
    sys.exit(main())
