"""Serve the web app on loopback with synthetic data, without Azure calls or email.

    python -m scripts.preview_web --port 8765

The real application runs against a temporary directory: the Archive holds the sample reports,
the Admin console can be edited, and analysis, diagnostics, and the feed are replaced.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import uvicorn

_NOW = datetime.now(timezone.utc)


def _configure(root: Path) -> None:
    """Point every setting at the temporary directory before the application is imported."""
    os.environ.update(
        AZBRIEF_SKIP_DOTENV="1",
        OTEL_SDK_DISABLED="true",
        LOG_LEVEL="WARNING",
        AZURE_TENANT_ID="00000000-0000-4000-8000-000000000000",
        FOUNDRY_PROJECT_ENDPOINT="https://contoso-ai.services.ai.azure.com/api/projects/azbrief",
        ADMIN_UI_ENABLED="true",
        ADMIN_REQUIRE_AUTH="false",
        ARCHIVE_UI_ENABLED="true",
        ARCHIVE_REQUIRE_AUTH="false",
        ARCHIVE_FILE_PATH=str(root / "archive"),
        CHECKPOINT_FILE_PATH=str(root / "checkpoint.json"),
        SUBSCRIBERS=(
            '[{"email": "operations@example.com", "name": "Deployment subscriber", '
            '"role": "Operations", "language": "ja"}]'
        ),
    )


async def _seed(resources: Optional[int]) -> list[Any]:
    """Store the sample reports and a few Admin entries; return the updates."""
    from scripts.sample_environment import ORGANIZATION
    from scripts.sample_reports import ENTERPRISE_RESOURCES, sample_reports
    from src.admin.configuration import get_admin_configuration
    from src.archive.models import ArchiveSource
    from src.archive.service import ArchiveService
    from src.config import Subscriber

    samples = await sample_reports(resources=resources or ENTERPRISE_RESOURCES)
    for index in range(max(30, len(samples))):
        update, report = samples[index % len(samples)]
        archive = ArchiveService(clock=lambda hours=index * 7: _NOW - timedelta(hours=hours))
        source = ArchiveSource.ADMIN_RUN if index % 2 else ArchiveSource.SCHEDULED_DIGEST
        await archive.archive_report(update, report, source)
    configuration = get_admin_configuration()
    await configuration.set_organization(ORGANIZATION)
    await configuration.add_automatic_run_time("09:00")
    await configuration.add_subscriber(
        Subscriber(
            email="platform@example.com",
            name="Platform team",
            role="Cloud Architect",
            focus_services=["AKS", "Storage"],
        )
    )
    return [update for update, _ in samples]


def _sample_runs() -> None:
    """Fill the run history with one run per status."""
    from src.orchestrator import RunSelection, get_run_store

    for index, status in enumerate(("partial", "failed", "completed", "running")):
        record = get_run_store().create(
            since=None, selection=RunSelection(mode="recent", recent_count=10)
        )
        record.source = "admin_run"
        record.status = status
        record.started_at = _NOW - timedelta(hours=4 - index)
        record.finished_at = (
            None if status == "running" else record.started_at + timedelta(minutes=6)
        )
        record.total, record.analyzed, record.relevant = 10, 4 if status == "running" else 9, 3
        if status in ("partial", "failed"):
            record.failed = 1
            record.error = "Analysis incomplete: 9 analyzed, 1 failed, 0 pending, 0 deferred"
            record.add_issue(
                "analysis",
                "Foundry agent 'azbrief-writer' request failed: RateLimitError",
                update_id="568586",
                update_title="Retirement: Support for Java 8, 11 and 17 in Azure Functions",
                error_type="FoundryAgentError",
                status_code=429,
                trace_id="4f0d2c1b9a8e4e53",
            )


def _sample_diagnostics() -> Any:
    """One result per state, as the Admin page has to show them."""
    from src.admin.diagnostics import (
        GROUP_TITLES,
        HINT_FOUNDRY_RBAC,
        HINT_READER,
        DiagnosticGroup,
        DiagnosticResult,
        DiagnosticsReport,
        worst_status,
    )

    rows: list[dict[str, Any]] = [
        dict(
            group="identity",
            id="identity_foundry",
            name="Token: Microsoft Foundry",
            status="ok",
            message="Token acquired (valid for 59 min)",
            latency_ms=412,
        ),
        dict(
            group="foundry",
            id="foundry_writer",
            name="Prompt Agent: writer",
            status="failed",
            message="HTTP 403 (PermissionDenied)",
            hint=HINT_FOUNDRY_RBAC,
            status_code=403,
            error_code="PermissionDenied",
            request_id="6b1f0c2e-8d4a",
            latency_ms=286,
            target="contoso-ai.services.ai.azure.com · agent azbrief-writer",
        ),
        dict(
            group="environment",
            id="environment_reader",
            name="Readable subscriptions",
            status="warning",
            message="698 subscription(s) readable; 22 of 720 configured subscriptions are not",
            hint=HINT_READER,
            status_code=200,
            latency_ms=530,
            target="https://management.azure.com",
        ),
        dict(
            group="mail",
            id="mail_delivery",
            name="Test email submission",
            status="skipped",
            message="Not tested. Trigger validation does not verify delivery.",
        ),
        dict(
            group="network",
            id="network_rss",
            name="Azure Update RSS feed",
            status="ok",
            message="Parsed 200 updates",
            status_code=200,
            latency_ms=233,
        ),
    ]
    results = [DiagnosticResult(**row) for row in rows]
    groups = [
        DiagnosticGroup(
            id=key,
            title=title,
            status=worst_status(item.status for item in results if item.group == key),
            results=[item for item in results if item.group == key],
        )
        for key, title in GROUP_TITLES.items()
        if any(item.group == key for item in results)
    ]
    counts = {
        status: sum(item.status == status for item in results)
        for status in ("ok", "warning", "failed", "skipped")
    }
    return DiagnosticsReport(
        ok=False, checked_at=_NOW, duration_ms=4218, counts=counts, groups=groups
    )


def create_app(root: Path, resources: Optional[int] = None) -> Any:
    """Build the application over a directory with synthetic data."""
    _configure(root)
    updates = asyncio.run(_seed(resources))
    _sample_runs()

    from fastapi import HTTPException

    import src.admin.router as admin_router
    from src.main import app
    from src.rss.parser import AzureUpdateParser

    async def feed(_: AzureUpdateParser) -> list[Any]:
        return updates

    async def diagnostics(**_: Any) -> Any:
        return _sample_diagnostics()

    def no_run(**_: Any) -> Any:
        raise HTTPException(409, "Synthetic preview: analysis and email delivery are disabled.")

    AzureUpdateParser.get_updates = feed  # type: ignore[method-assign]
    admin_router.run_admin_diagnostics = diagnostics  # type: ignore[assignment]
    admin_router.start_run = no_run  # type: ignore[assignment]
    return app


def main() -> None:
    """Start the preview on the local interface only."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="azbrief-preview-") as directory:
        app = create_app(Path(directory))
        print(f"http://127.0.0.1:{arguments.port}/archive  (synthetic data)", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=arguments.port, log_level="warning")


if __name__ == "__main__":
    main()
