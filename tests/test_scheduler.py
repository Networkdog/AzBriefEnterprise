"""Entry point of the triggered WebJob; its exit code marks an execution as failed."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

import src.scheduler as scheduler
from src.admin.configuration import AutomaticRunLease

UTC = timezone.utc
LEASE = AutomaticRunLease(
    schedule_key="admin:1",
    scheduled_for=datetime(2026, 9, 1, 14, 30, tzinfo=UTC),
    claimed_at=datetime(2026, 9, 1, 14, 31, tzinfo=UTC),
)


def test_scheduler_logs_unhandled_error_and_flushes_before_exit(monkeypatch):
    async def fail(dry_run=False):
        raise RuntimeError("synthetic initialization failure")

    logger = MagicMock()
    flush = MagicMock()
    monkeypatch.setenv("SCHEDULE_DISPATCH_ENABLED", "false")
    monkeypatch.setattr(scheduler, "setup_logging", lambda **kwargs: None)
    monkeypatch.setattr(scheduler, "run_scheduled_digest", fail)
    monkeypatch.setattr(scheduler, "logger", logger)
    monkeypatch.setattr(scheduler, "flush_telemetry", flush)

    with pytest.raises(SystemExit) as exited:
        scheduler.main()
    assert exited.value.code == 1
    logger.exception.assert_called_once_with("scheduler_failed")
    flush.assert_called_once_with()


class _FakeAnalyzer:
    def __init__(self):
        self.closed = []

    async def close(self):
        self.closed.append(True)


@pytest.fixture
def wired(monkeypatch):
    """Replace the heavy services and capture the record execute_run receives."""
    analyzer = _FakeAnalyzer()
    archive = object()
    captured = {}

    monkeypatch.setattr("src.agent.analyzer.UpdateAnalyzer", lambda organization: analyzer)
    monkeypatch.setattr("src.email.service.EmailService", lambda: object())
    monkeypatch.setattr("src.archive.service.ArchiveService", lambda: archive)
    monkeypatch.setattr("src.rss.parser.AzureUpdateParser", lambda: object())

    def _install(status: str, watermark=None):
        async def _fake_execute(record, *args, **_kwargs):
            record.status = status
            record.watermark = watermark
            record.finished_at = datetime.now(UTC)
            captured["record"] = record
            captured["archive"] = args[3]
            return record

        monkeypatch.setattr("src.orchestrator.execute_run", _fake_execute)
        return captured, analyzer

    return _install


class TestRunScheduledDigest:
    @pytest.mark.asyncio
    async def test_completed_run_exits_zero(self, wired):
        captured, _ = wired("completed", datetime(2026, 8, 24, 2, 0, tzinfo=UTC))
        assert await scheduler.run_scheduled_digest() == 0
        assert captured["record"].dry_run is False
        assert captured["record"].source == "scheduled_digest"
        assert captured["archive"] is not None

    @pytest.mark.asyncio
    async def test_failed_run_exits_non_zero(self, wired):
        wired("failed")
        assert await scheduler.run_scheduled_digest() == 1

    @pytest.mark.asyncio
    async def test_no_since_is_passed_so_the_checkpoint_decides(self, wired):
        captured, _ = wired("completed")
        await scheduler.run_scheduled_digest()
        assert captured["record"].since is None

    @pytest.mark.asyncio
    async def test_dry_run_is_forwarded(self, wired):
        captured, _ = wired("completed")
        await scheduler.run_scheduled_digest(dry_run=True)
        assert captured["record"].dry_run is True

    @pytest.mark.asyncio
    async def test_http_clients_are_released(self, wired):
        _, analyzer = wired("completed")
        await scheduler.run_scheduled_digest()
        assert analyzer.closed == [True]


class TestDispatchScheduledDigest:
    @pytest.mark.asyncio
    async def test_idle_dispatch_does_not_construct_the_analysis_runtime(self, monkeypatch):
        class Configuration:
            async def claim_due_automatic_run(self, now=None):
                return None

        called = []
        monkeypatch.setattr(
            "src.admin.configuration.get_admin_configuration",
            lambda: Configuration(),
        )
        monkeypatch.setattr(
            scheduler, "run_scheduled_digest", lambda dry_run=False: called.append(1)
        )

        assert await scheduler.dispatch_scheduled_digest() == 0
        assert called == []

    @pytest.mark.asyncio
    async def test_due_dispatch_runs_once_and_releases_the_lease(self, monkeypatch):
        class Configuration:
            def __init__(self):
                self.released = []

            async def claim_due_automatic_run(self, now=None):
                return LEASE

            async def release_automatic_run(self, claimed):
                self.released.append(claimed)

        configuration = Configuration()

        async def run(dry_run=False):
            return 0

        monkeypatch.setattr(
            "src.admin.configuration.get_admin_configuration",
            lambda: configuration,
        )
        monkeypatch.setattr(scheduler, "run_scheduled_digest", run)

        assert await scheduler.dispatch_scheduled_digest() == 0
        assert configuration.released == [LEASE]

    @pytest.mark.asyncio
    async def test_the_lease_is_renewed_while_the_digest_runs(self, monkeypatch):
        configuration = AsyncMock()
        configuration.claim_due_automatic_run.return_value = LEASE
        # Storage that does not answer once must not end the run.
        configuration.renew_automatic_run.side_effect = [OSError("no answer"), *[None] * 1000]

        async def run(dry_run=False):
            while configuration.renew_automatic_run.await_count < 2:
                await asyncio.sleep(0)
            return 0

        monkeypatch.setattr("src.admin.configuration.LEASE_RENEWAL_S", 0)
        monkeypatch.setattr(
            "src.admin.configuration.get_admin_configuration", lambda: configuration
        )
        monkeypatch.setattr(scheduler, "run_scheduled_digest", run)

        assert await asyncio.wait_for(scheduler.dispatch_scheduled_digest(), 5) == 0
        configuration.renew_automatic_run.assert_awaited_with(LEASE)
        configuration.release_automatic_run.assert_awaited_once_with(LEASE)
