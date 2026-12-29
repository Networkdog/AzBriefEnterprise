"""Scheduled digest run — entry point for the App Service triggered WebJob.

The job selects new updates, explains them, delivers the digests, and advances the checkpoint.

The start point comes from the durable checkpoint and the watermark is written
back only when the run completes, so a failed execution (exit code 1) leaves the
window in place for the next one.

The WebJob (``webjobs/triggered/azbrief-digest-dispatcher``) starts this module on a short
NCRONTAB cadence. With ``SCHEDULE_DISPATCH_ENABLED=true`` each start only claims a *due*
schedule occurrence through the ETag-protected lease, so overlapping starts (a scaled-out plan,
a slow previous run) cannot analyse the same window twice.

    python -m src.scheduler
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime
from typing import Optional

from structlog import get_logger

from src.agent.telemetry import flush_telemetry
from src.logging_config import setup_logging

logger = get_logger()


async def run_scheduled_digest(dry_run: bool = False) -> int:
    """Run one orchestrated digest and report a process exit code.

    Args:
        dry_run: Collect targets without analysing or sending email.

    Returns:
        0 when the run completed, 1 otherwise.
    """
    from src.admin.configuration import get_admin_configuration
    from src.agent.analyzer import UpdateAnalyzer
    from src.archive.models import ArchiveSource
    from src.archive.service import ArchiveService
    from src.email.service import EmailService
    from src.orchestrator import RunRecord, execute_run
    from src.rss.parser import AzureUpdateParser

    analyzer = UpdateAnalyzer(organization=get_admin_configuration().get_organization)
    record = RunRecord(
        run_id=uuid.uuid4().hex,
        source=ArchiveSource.SCHEDULED_DIGEST.value,
        dry_run=dry_run,
    )

    try:
        await execute_run(
            record,
            analyzer,
            EmailService(),
            AzureUpdateParser(),
            ArchiveService(),
        )
    finally:
        await analyzer.close()

    summary = record.to_dict()
    if record.status != "completed":
        logger.error("scheduled_run_failed", **summary)
        return 1
    logger.info("scheduled_run_complete", **summary)
    return 0


async def _keep_lease(configuration, lease) -> None:
    """Renew the lease until the run ends. A run that is cut off stops renewing and starts again."""
    from src.admin.configuration import LEASE_RENEWAL_S

    while True:
        await asyncio.sleep(LEASE_RENEWAL_S)
        try:
            await configuration.renew_automatic_run(lease)
        except Exception as exc:
            logger.warning("scheduled_dispatch_renew_failed", error=str(exc))


async def dispatch_scheduled_digest(
    dry_run: bool = False,
    now: Optional[datetime] = None,
) -> int:
    """Run only when one durable automatic schedule occurrence is due."""
    from src.admin.configuration import get_admin_configuration

    configuration = get_admin_configuration()
    try:
        lease = await configuration.claim_due_automatic_run(now=now)
    except Exception as exc:
        logger.error("scheduled_dispatch_claim_failed", error=str(exc))
        return 1

    if lease is None:
        logger.info("scheduled_dispatch_idle")
        return 0

    logger.info(
        "scheduled_dispatch_claimed",
        schedule_key=lease.schedule_key,
        scheduled_for=lease.scheduled_for.isoformat(),
        starts=lease.starts,
    )
    result = 1
    keeper = asyncio.create_task(_keep_lease(configuration, lease))
    try:
        result = await run_scheduled_digest(dry_run=dry_run)
    except Exception as exc:
        logger.error("scheduled_dispatch_run_failed", error=str(exc))
    finally:
        keeper.cancel()
    try:
        await configuration.release_automatic_run(lease)
    except Exception as exc:
        logger.error("scheduled_dispatch_release_failed", error=str(exc))
        return 1
    return result


def main() -> None:
    """Console entry point for the App Service triggered WebJob."""
    setup_logging(file_enabled=False)
    dry_run = os.environ.get("DRY_RUN", "false").strip().lower() == "true"
    dispatch_enabled = (
        os.environ.get("SCHEDULE_DISPATCH_ENABLED", "false").strip().lower() == "true"
    )
    run = dispatch_scheduled_digest if dispatch_enabled else run_scheduled_digest
    try:
        exit_code = asyncio.run(run(dry_run=dry_run))
    except Exception:
        logger.exception("scheduler_failed")
        exit_code = 1
    finally:
        flush_telemetry()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
