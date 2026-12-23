"""Tests for the orchestrated digest pipeline (enterprise profile)."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from structlog.contextvars import bound_contextvars, get_contextvars

from src.agent.scope import AnalysisScope
from src.archive.models import ArchiveReceipt
from src.config import get_settings
from src.orchestrator import (
    MAX_RUN_ISSUES,
    RunRecord,
    RunSelection,
    RunStore,
    _filter_updates,
    _send_digest,
    _WatermarkCursor,
    execute_run,
    parse_iso_utc,
)

UTC = timezone.utc


def _update(index: int, published: datetime) -> SimpleNamespace:
    return SimpleNamespace(id=f"u{index}", title=f"Update {index}", published_date=published)


def _targets(count: int) -> list[SimpleNamespace]:
    base = datetime(2026, 8, 1, tzinfo=UTC)
    return [_update(i, base + timedelta(hours=i)) for i in range(count)]


class TestWatermarkCursor:
    """Only the contiguous prefix of finished updates may be reported."""

    def test_no_watermark_before_the_first_finishes(self):
        cursor = _WatermarkCursor(_targets(3))
        cursor.finish(2)
        cursor.finish(1)
        assert cursor.watermark is None
        assert cursor.pending == 3

    def test_prefix_advances_when_the_gap_closes(self):
        targets = _targets(3)
        cursor = _WatermarkCursor(targets)
        cursor.finish(2)
        cursor.finish(0)
        assert cursor.watermark == targets[0].published_date
        cursor.finish(1)
        # Closing the gap releases everything up to the newest finished update.
        assert cursor.watermark == targets[2].published_date
        assert cursor.pending == 0

    def test_watermark_never_moves_backwards(self):
        targets = _targets(2)
        cursor = _WatermarkCursor(targets)
        cursor.finish(0)
        cursor.finish(1)
        first = cursor.watermark
        cursor.finish(1)
        assert cursor.watermark == first

    def test_missing_published_date_is_tolerated(self):
        targets = [_update(0, None), _update(1, datetime(2026, 8, 2, tzinfo=UTC))]
        cursor = _WatermarkCursor(targets)
        cursor.finish(0)
        assert cursor.watermark is None


class TestFilterUpdates:
    """Window selection mirrors the runbook's incremental behaviour."""

    def test_only_newer_updates_are_selected_and_sorted(self):
        since = datetime(2026, 8, 1, 2, tzinfo=UTC)
        targets = _targets(5)
        selected = _filter_updates(list(reversed(targets)), since)
        assert [u.id for u in selected] == ["u3", "u4"]

    def test_updates_without_a_date_are_skipped(self):
        since = datetime(2026, 1, 1, tzinfo=UTC)
        assert _filter_updates([_update(0, None)], since) == []

    def test_boundary_is_exclusive(self):
        targets = _targets(1)
        assert _filter_updates(targets, targets[0].published_date) == []


class TestParseIsoUtc:
    def test_none_and_empty_are_none(self):
        assert parse_iso_utc(None) is None
        assert parse_iso_utc("") is None

    def test_zulu_suffix_is_accepted(self):
        assert parse_iso_utc("2026-08-18T09:00:00Z") == datetime(2026, 8, 18, 9, tzinfo=UTC)

    def test_naive_input_is_treated_as_utc(self):
        assert parse_iso_utc("2026-08-18T09:00:00") == datetime(2026, 8, 18, 9, tzinfo=UTC)

    def test_malformed_input_raises(self):
        with pytest.raises(ValueError):
            parse_iso_utc("yesterday")


class TestRunStore:
    def test_oldest_records_are_evicted(self):
        store = RunStore(max_runs=3)
        created = [store.create(since=None) for _ in range(5)]
        assert store.get(created[0].run_id) is None
        assert store.get(created[-1].run_id) is not None

    def test_recent_is_newest_first(self):
        store = RunStore()
        first = store.create(since=None)
        second = store.create(since=None)
        assert [r.run_id for r in store.recent(2)] == [second.run_id, first.run_id]

    def test_active_count_tracks_unfinished_runs(self):
        store = RunStore()
        record = store.create(since=None)
        assert store.active_count == 1
        record.status = "completed"
        assert store.active_count == 0


class _FakeParser:
    def __init__(self, updates):
        self._updates = updates

    async def get_updates(self):
        return self._updates


class _SelectingParser(_FakeParser):
    def __init__(self, updates):
        super().__init__(updates)
        self.calls = []

    async def get_updates(self):
        self.calls.append(("recent",))
        return self._updates

    async def get_updates_by_date_range(self, start_date, end_date):
        self.calls.append(("date_range", start_date, end_date))
        return self._updates

    async def fetch_update_by_id(self, update_id):
        self.calls.append(("update_id", update_id))
        return self._updates[0] if self._updates else None

    async def get_update_by_url(self, update_url):
        self.calls.append(("update_url", update_url))
        return self._updates[0] if self._updates else None


class _FakeAnalyzer:
    """Analyzer stub; `fail_ids` makes specific updates raise."""

    def __init__(self, fail_ids=()):
        self.fail_ids = set(fail_ids)
        self.seen: list[str] = []
        self.scopes: list[AnalysisScope | None] = []

    async def analyze_update(self, update, scope=None):
        self.seen.append(update.id)
        self.scopes.append(scope)
        if update.id in self.fail_ids:
            raise RuntimeError("analysis exploded")
        return SimpleNamespace(should_notify=True, relevance=SimpleNamespace(value="action"))

    async def customize_for_subscriber(self, result, _subscriber, _update):
        return result


class _FakeEmailService:
    def __init__(self, delivered: bool = True):
        self.calls: list[dict] = []
        self.messages: list[dict] = []
        self._delivered = delivered

    async def send_digest_report(self, items, date_range=None, recipient=None, language=None):
        self.calls.append({"items": len(items), "recipient": recipient})
        self.messages.append(
            {"items": items, "date_range": date_range, "recipient": recipient, "language": language}
        )
        return self._delivered


class _FakeArchiveService:
    configured = True

    def __init__(self, events=None, fail_ids=()):
        self.events = events if events is not None else []
        self.fail_ids = set(fail_ids)
        self.seen: list[tuple[str, str, str]] = []

    async def archive_analysis(self, update, _result, source, run_id=""):
        self.events.append(f"archive:{update.id}")
        self.seen.append((update.id, source.value, run_id))
        if update.id in self.fail_ids:
            raise RuntimeError("archive unavailable")
        return ArchiveReceipt(
            archived=True,
            archive_id=f"8211694095999-{int(update.id[1:]) + 1:032x}",
            object_name=f"entries/{update.id}.json",
        )

    def detail_url(self, archive_id):
        return f"https://archive.example/{archive_id}"


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class TestExecuteRun:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("fails", [False, True])
    async def test_run_context_is_bound_to_child_operations_and_restored(
        self, monkeypatch: pytest.MonkeyPatch, fails: bool
    ) -> None:
        observed = []

        class Parser:
            async def get_updates(self):
                observed.append(get_contextvars()["run_id"])
                if fails:
                    raise RuntimeError("synthetic selection failure")
                return []

        monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
        record = RunRecord(run_id="context-run", since=datetime(2026, 1, 1, tzinfo=UTC))
        with bound_contextvars(run_id="outer-run"):
            await execute_run(record, _FakeAnalyzer(), None, Parser())
            assert get_contextvars()["run_id"] == "outer-run"

        assert observed == ["context-run"]
        assert record.status == ("failed" if fails else "completed")

    def test_run_api_redacts_error_details(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.error_logging._secret_values", ())
        record = RunRecord(
            run_id="redaction-run",
            error="Failure for user@example.com; api_key=private-key",
        )
        serialized = record.to_dict()
        assert "user@example.com" not in serialized["error"]
        assert "private-key" not in serialized["error"]
        assert "Failure for" in serialized["error"]

    def test_update_url_selector_accepts_localized_azure_update_paths(self):
        selection = RunSelection(
            mode="update_url",
            update_url="https://azure.microsoft.com/ko-kr/updates/example-update/",
        )

        assert selection.mode == "update_url"

    @pytest.mark.parametrize("recent_count", [None, 0, -1])
    def test_recent_selector_requires_positive_count(self, recent_count: int | None):
        with pytest.raises(ValueError, match="recent_count must be at least 1"):
            RunSelection(mode="recent", recent_count=recent_count)

    @pytest.mark.parametrize(("available", "requested"), [(5, 2), (300, 101), (300, 250), (5, 250)])
    @pytest.mark.asyncio
    async def test_recent_selector_analyses_only_the_newest_requested_updates(
        self, available: int, requested: int
    ):
        parser = _SelectingParser(_targets(available))
        analyzer = _FakeAnalyzer()
        record = RunRecord(
            run_id="recent",
            selection=RunSelection(mode="recent", recent_count=requested),
            commit_checkpoint=False,
        )

        await execute_run(record, analyzer, _FakeEmailService(), parser)

        assert analyzer.seen == [
            f"u{index}" for index in range(max(0, available - requested), available)
        ]
        assert parser.calls == [("recent",)]
        assert record.status == "completed"
        assert record.total == record.analyzed == min(available, requested)
        assert record.checkpoint_committed is False

    @pytest.mark.parametrize("target_count", [2, 101, 250])
    @pytest.mark.asyncio
    async def test_date_range_selector_uses_the_history_aware_parser_path(self, target_count: int):
        targets = _targets(target_count)
        parser = _SelectingParser(list(reversed(targets)))
        analyzer = _FakeAnalyzer()
        start = datetime(2026, 8, 1, tzinfo=UTC)
        end = datetime(2026, 8, 15, tzinfo=UTC)
        record = RunRecord(
            run_id="range",
            selection=RunSelection(mode="date_range", start_date=start, end_date=end),
            commit_checkpoint=False,
        )

        await execute_run(record, analyzer, _FakeEmailService(), parser)

        assert parser.calls == [("date_range", start, end)]
        assert analyzer.seen == [target.id for target in targets]
        assert record.status == "completed"
        assert record.total == record.analyzed == target_count
        assert record.checkpoint_committed is False

    @pytest.mark.asyncio
    async def test_update_id_and_url_selectors_use_direct_lookup_methods(self):
        target = _targets(1)
        for selection, expected in (
            (RunSelection(mode="update_id", update_id="12345"), ("update_id", "12345")),
            (
                RunSelection(
                    mode="update_url",
                    update_url="https://azure.microsoft.com/en-us/updates?id=12345",
                ),
                ("update_url", "https://azure.microsoft.com/en-us/updates?id=12345"),
            ),
        ):
            parser = _SelectingParser(target)
            record = RunRecord(
                run_id=selection.mode,
                selection=selection,
                commit_checkpoint=False,
            )

            await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), parser)

            assert parser.calls == [expected]
            assert record.analyzed == 1

    @pytest.mark.asyncio
    async def test_empty_window_completes_without_email(self):
        record = RunRecord(run_id="r1", since=datetime(2026, 8, 5, tzinfo=UTC))
        email = _FakeEmailService()
        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(_targets(3)))
        assert record.status == "completed"
        assert record.total == 0
        assert email.calls == []

    @pytest.mark.asyncio
    async def test_all_updates_analysed_and_digest_sent(self):
        targets = _targets(3)
        record = RunRecord(run_id="r2", since=datetime(2026, 7, 1, tzinfo=UTC))
        analyzer = _FakeAnalyzer()
        email = _FakeEmailService()
        await execute_run(record, analyzer, email, _FakeParser(targets))

        assert record.status == "completed"
        assert record.analyzed == 3
        assert record.relevant == 3
        assert record.failed == 0
        assert record.email_sent is True
        assert record.watermark == targets[-1].published_date
        assert email.calls == [{"items": 3, "recipient": None}]

    @pytest.mark.asyncio
    async def test_recent_100_updates_send_one_digest_per_release_week(self):
        base = datetime(2026, 8, 1, tzinfo=UTC)
        targets = [
            _update(index, base + timedelta(days=index // 10, minutes=index % 10))
            for index in range(100)
        ]
        record = RunRecord(
            run_id="weekly-100",
            selection=RunSelection(mode="recent", recent_count=100),
            commit_checkpoint=False,
        )
        email = _FakeEmailService()

        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(list(reversed(targets))))

        assert record.analyzed == 100
        assert record.email_sent is True
        assert email.calls == [{"items": count, "recipient": None} for count in (20, 70, 10)]
        assert [message["date_range"] for message in email.messages] == [
            "2026-07-27 ~ 2026-08-02",
            "2026-08-03 ~ 2026-08-09",
            "2026-08-10 ~ 2026-08-16",
        ]
        assert [item["update"].id for message in email.messages for item in message["items"]] == [
            target.id for target in targets
        ]

    @pytest.mark.asyncio
    async def test_digest_groups_offset_dates_in_utc_and_keeps_undated_separate(self):
        targets = [
            _update(0, datetime(2026, 8, 3, 1, tzinfo=timezone(timedelta(hours=9)))),
            _update(1, datetime(2026, 8, 2, 23)),
            _update(2, datetime(2026, 8, 3, tzinfo=UTC)),
            _update(3, None),
        ]
        email = _FakeEmailService()

        delivered = await _send_digest(
            [
                {"update": target, "result": SimpleNamespace(should_notify=True)}
                for target in targets
            ],
            _FakeAnalyzer(),
            email,
        )

        assert delivered is True
        assert [message["date_range"] for message in email.messages] == [
            "2026-07-27 ~ 2026-08-02",
            "2026-08-03 ~ 2026-08-09",
            "N/A",
        ]
        assert [len(message["items"]) for message in email.messages] == [2, 1, 1]

    @pytest.mark.asyncio
    async def test_digest_week_crosses_year_boundary_and_preserves_publication_order(self):
        targets = [
            _update(0, datetime(2026, 12, 31, tzinfo=UTC)),
            _update(1, datetime(2027, 1, 3, 23, 59, tzinfo=UTC)),
            _update(2, datetime(2027, 1, 4, tzinfo=UTC)),
        ]
        email = _FakeEmailService()

        delivered = await _send_digest(
            [
                {"update": target, "result": SimpleNamespace(should_notify=True)}
                for target in reversed(targets)
            ],
            _FakeAnalyzer(),
            email,
        )

        assert delivered is True
        assert [message["date_range"] for message in email.messages] == [
            "2026-12-28 ~ 2027-01-03",
            "2027-01-04 ~ 2027-01-10",
        ]
        assert [[item["update"].id for item in message["items"]] for message in email.messages] == [
            ["u0", "u1"],
            ["u2"],
        ]

    @pytest.mark.asyncio
    async def test_archive_is_committed_before_digest_and_cursor_completion(self):
        events = []

        class _OrderedEmailService(_FakeEmailService):
            async def send_digest_report(self, items, **kwargs):
                events.append("email")
                assert all(item["archive_id"] for item in items)
                return await super().send_digest_report(items, **kwargs)

        targets = _targets(2)
        record = RunRecord(
            run_id="archive-order",
            source="scheduled_digest",
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )
        archive = _FakeArchiveService(events=events)

        await execute_run(
            record,
            _FakeAnalyzer(),
            _OrderedEmailService(),
            _FakeParser(targets),
            archive,
        )

        assert events == ["archive:u0", "archive:u1", "email"]
        assert record.archived == 2
        assert record.archive_failed == 0
        assert archive.seen[0][1:] == ("scheduled_digest", "archive-order")

    @pytest.mark.asyncio
    async def test_subscriber_customization_does_not_archive_twice(self, monkeypatch):
        import json

        monkeypatch.setenv(
            "SUBSCRIBERS",
            json.dumps([{"email": "reader@co.com", "name": "Reader", "language": "ko"}]),
        )
        get_settings.cache_clear()
        target = _targets(1)
        record = RunRecord(
            run_id="archive-once",
            source="scheduled_digest",
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )
        archive = _FakeArchiveService()

        await execute_run(
            record,
            _FakeAnalyzer(),
            _FakeEmailService(),
            _FakeParser(target),
            archive,
        )

        assert [item[0] for item in archive.seen] == ["u0"]

    @pytest.mark.asyncio
    async def test_managed_subscriber_receives_the_digest(self, monkeypatch):
        from src.config import Subscriber

        class Configuration:
            async def get_subscribers(self):
                return [
                    Subscriber(
                        email="managed@example.com",
                        name="Managed",
                        language="en",
                    )
                ]

        monkeypatch.setattr(
            "src.orchestrator.get_admin_configuration",
            lambda: Configuration(),
        )
        target = _targets(1)
        record = RunRecord(
            run_id="managed-subscriber",
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )
        email = _FakeEmailService()

        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(target))

        assert record.email_sent is True
        assert email.calls == [{"items": 1, "recipient": "managed@example.com"}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failed_recipient", [None, "two@example.com"])
    async def test_weekly_digests_preserve_recipients_languages_and_run_logs(
        self, monkeypatch, failed_recipient
    ):
        from src.config import Subscriber

        class Configuration:
            async def get_subscribers(self):
                return [
                    Subscriber(email="one@example.com", name="One", language="en"),
                    Subscriber(email="two@example.com", name="Two", language="ko"),
                ]

        class SelectiveEmailService(_FakeEmailService):
            async def send_digest_report(self, items, **kwargs):
                await super().send_digest_report(items, **kwargs)
                return kwargs["recipient"] != failed_recipient

        monkeypatch.setattr("src.orchestrator.get_admin_configuration", lambda: Configuration())
        logger = Mock()
        monkeypatch.setattr("src.orchestrator.logger", logger)
        record = RunRecord(
            run_id="weekly-subscribers",
            selection=RunSelection(mode="recent", recent_count=72),
            commit_checkpoint=False,
        )
        email = SelectiveEmailService()

        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(_targets(72)))

        assert [
            (message["date_range"], message["recipient"], message["language"])
            for message in email.messages
        ] == [
            (week, recipient, language)
            for week in ("2026-07-27 ~ 2026-08-02", "2026-08-03 ~ 2026-08-09")
            for recipient, language in (("one@example.com", "en"), ("two@example.com", "ko"))
        ]
        assert [len(message["items"]) for message in email.messages] == [48, 48, 24, 24]
        assert record.email_sent is (failed_recipient is None)
        assert record.status == ("completed" if failed_recipient is None else "partial")
        week_logs = [
            call.kwargs
            for call in logger.info.call_args_list
            if call.args[0] == "orchestrator_weekly_digest_complete"
        ]
        assert [log["week_range"] for log in week_logs] == [
            "2026-07-27 ~ 2026-08-02",
            "2026-08-03 ~ 2026-08-09",
        ]
        assert [log["update_count"] for log in week_logs] == [48, 24]
        assert all(log["run_id"] == record.run_id for log in week_logs)
        assert all(log["delivered"] is (failed_recipient is None) for log in week_logs)

    @pytest.mark.asyncio
    async def test_subscribers_with_the_same_scope_share_one_scoped_analysis(self, monkeypatch):
        from src.config import Subscriber

        class Configuration:
            async def get_subscribers(self):
                return [
                    Subscriber(
                        email="one@example.com",
                        name="One",
                        management_groups=["platform-mg"],
                        subscriptions=[
                            "11111111-1111-1111-1111-111111111111",
                            "22222222-2222-2222-2222-222222222222",
                        ],
                        resource_groups=["production-rg"],
                    ),
                    Subscriber(
                        email="two@example.com",
                        name="Two",
                        management_groups=["PLATFORM-MG"],
                        subscriptions=[
                            "22222222-2222-2222-2222-222222222222",
                            "11111111-1111-1111-1111-111111111111",
                        ],
                        resource_groups=["Production-RG"],
                    ),
                ]

        monkeypatch.setattr(
            "src.orchestrator.get_admin_configuration",
            lambda: Configuration(),
        )
        analyzer = _FakeAnalyzer()
        email = _FakeEmailService()
        record = RunRecord(
            run_id="scoped-subscribers",
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )

        await execute_run(record, analyzer, email, _FakeParser(_targets(1)))

        assert analyzer.seen == ["u0", "u0"]
        assert analyzer.scopes[0] is None
        assert analyzer.scopes[1] == AnalysisScope(
            management_groups=["platform-mg"],
            subscriptions=[
                "11111111-1111-1111-1111-111111111111",
                "22222222-2222-2222-2222-222222222222",
            ],
            resource_groups=["production-rg"],
        )
        assert {call["recipient"] for call in email.calls} == {
            "one@example.com",
            "two@example.com",
        }

    @pytest.mark.asyncio
    async def test_scoped_analysis_failure_never_falls_back_to_canonical_result(self, monkeypatch):
        from src.config import Subscriber

        class Configuration:
            async def get_subscribers(self):
                return [
                    Subscriber(
                        email="scoped@example.com",
                        name="Scoped",
                        subscriptions=["11111111-1111-1111-1111-111111111111"],
                    )
                ]

        class ScopedFailureAnalyzer(_FakeAnalyzer):
            async def analyze_update(self, update, scope=None):
                if scope and scope.is_bounded:
                    raise RuntimeError("scoped query failed")
                return await super().analyze_update(update, scope=scope)

        class RecordingEmailService(_FakeEmailService):
            async def send_digest_report(self, items, **kwargs):
                assert items[0]["result"] is None
                assert items[0]["skip_reason"]
                assert items[0]["archive_url"] == ""
                return await super().send_digest_report(items, **kwargs)

        monkeypatch.setattr(
            "src.orchestrator.get_admin_configuration",
            lambda: Configuration(),
        )
        record = RunRecord(
            run_id="scoped-failure",
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )

        await execute_run(
            record,
            ScopedFailureAnalyzer(),
            RecordingEmailService(),
            _FakeParser(_targets(1)),
        )

        assert record.email_sent is True

    @pytest.mark.asyncio
    async def test_expired_run_budget_does_not_start_scoped_analysis(self, monkeypatch):
        from src.config import Subscriber

        class Configuration:
            async def get_subscribers(self):
                return [
                    Subscriber(
                        email="scoped@example.com",
                        name="Scoped",
                        management_groups=["platform-mg"],
                    )
                ]

        class Deadline:
            def has_budget_for(self, _estimate):
                return False

        class RecordingEmailService(_FakeEmailService):
            async def send_digest_report(self, items, **kwargs):
                assert items[0]["result"] is None
                assert items[0]["subscriber_scope_bounded"] is True
                return await super().send_digest_report(items, **kwargs)

        monkeypatch.setattr(
            "src.orchestrator.get_admin_configuration",
            lambda: Configuration(),
        )
        analyzer = _FakeAnalyzer()
        delivered = await _send_digest(
            [
                {
                    "update": _targets(1)[0],
                    "result": SimpleNamespace(should_notify=True),
                    "skip_reason": "",
                    "archive_url": "https://archive.example/canonical",
                }
            ],
            analyzer,
            RecordingEmailService(),
            deadline=Deadline(),
            estimate_s=60,
        )

        assert delivered is True
        assert analyzer.seen == []

    @pytest.mark.asyncio
    async def test_a_rejected_digest_is_not_reported_as_sent(self):
        """A transport rejection must reach the record instead of reading as delivered."""
        targets = _targets(3)
        record = RunRecord(run_id="r2b", since=datetime(2026, 7, 1, tzinfo=UTC))
        email = _FakeEmailService(delivered=False)

        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(targets))

        assert record.analyzed == 3
        assert record.email_sent is False
        assert record.status == "partial"
        assert "weekly digests were not delivered" in record.error
        assert email.calls == [{"items": 3, "recipient": None}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("late_success", "budget_expires"), [(True, False), (False, False), (True, True)]
    )
    async def test_failure_guard_waits_for_inflight_analyses(
        self, monkeypatch: pytest.MonkeyPatch, late_success: bool, budget_expires: bool
    ):
        monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "3")
        release_success = asyncio.Event()
        third_failure = asyncio.Event()
        no_budget = asyncio.Event()
        if budget_expires:
            monkeypatch.setattr(
                "src.agent.resilience.RunDeadline",
                lambda budget_s: SimpleNamespace(
                    has_budget_for=lambda estimate_s: not no_budget.is_set()
                ),
            )

        class DelayedSuccessAnalyzer(_FakeAnalyzer):
            async def analyze_update(self, update, scope=None):
                if update.id == "u0":
                    await release_success.wait()
                if update.id == "u3":
                    third_failure.set()
                return await super().analyze_update(update, scope)

        targets = _targets(100)
        fail_ids = {"u1", "u2", "u3"} if late_success else {"u0", "u1", "u2", "u3"}
        analyzer = DelayedSuccessAnalyzer(fail_ids=fail_ids)
        email = _FakeEmailService()
        archive = _FakeArchiveService()
        record = RunRecord(
            run_id="late-success-manual",
            source="admin_run",
            selection=RunSelection(mode="recent", recent_count=100),
            commit_checkpoint=False,
            send_email=False,
        )
        execution = asyncio.create_task(
            execute_run(record, analyzer, email, _FakeParser(targets), archive)
        )
        try:
            await asyncio.wait_for(third_failure.wait(), timeout=2)
            await asyncio.sleep(0)
        finally:
            if budget_expires:
                no_budget.set()
            release_success.set()
        await asyncio.wait_for(execution, timeout=2)

        continued = late_success and not budget_expires
        analyzed = 97 if continued else int(late_success)
        assert record.total == 100
        assert len(analyzer.seen) == (100 if continued else 4)
        assert record.analyzed == record.archived == analyzed
        assert record.failed == (3 if late_success else 4)
        assert record.pending == (0 if continued else 96)
        assert record.deferred == (96 if budget_expires else 0)
        assert record.status == "partial"
        assert record.watermark == targets[-1 if continued else 3].published_date
        assert record.checkpoint_committed is False
        assert ("Analysis stopped" in record.error) is not late_success
        assert email.calls == []

    @pytest.mark.asyncio
    async def test_consecutive_failures_mark_unfinished_manual_run_partial(self, monkeypatch):
        monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "1")
        logger = Mock()
        monkeypatch.setattr("src.orchestrator.logger", logger)
        targets = _targets(100)
        analyzer = _FakeAnalyzer(fail_ids={target.id for target in targets[4:]})
        email = _FakeEmailService()
        record = RunRecord(
            run_id="partial-manual",
            selection=RunSelection(mode="recent", recent_count=100),
            commit_checkpoint=False,
        )

        await execute_run(record, analyzer, email, _FakeParser(targets))

        assert record.total == 100
        assert record.analyzed == 4
        assert record.failed == 3
        assert record.pending == 93
        assert record.status == "partial"
        assert "3 failed" in record.error
        assert "93 pending" in record.error
        assert "pending targets were not run" in record.error
        assert record.email_sent is True
        assert record.checkpoint_committed is False
        assert email.calls == [{"items": 4, "recipient": None}]
        assert [issue["stage"] for issue in record.issues] == ["analysis"] * 3 + ["halted"]
        assert "93 target(s) were not run" in record.issues[-1]["message"]
        assert "first issue: [analysis] u" in record.error
        logger.warning.assert_any_call(
            "orchestrator_analysis_halted",
            run_id=record.run_id,
            reason="consecutive_analysis_failures",
            consecutive_failures=3,
            failure_threshold=3,
            analyzed=4,
            failed=3,
            pending=93,
            deferred=0,
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("raise_error", [False, True])
    async def test_failed_weekly_delivery_does_not_skip_later_weeks_or_report_success(
        self, raise_error
    ):
        class _RejectFirstWeek(_FakeEmailService):
            async def send_digest_report(self, items, **kwargs):
                await super().send_digest_report(items, **kwargs)
                if raise_error and len(self.calls) == 1:
                    raise RuntimeError("Synthetic delivery failure")
                return len(self.calls) > 1

        email = _RejectFirstWeek()
        record = RunRecord(
            run_id="partial-delivery",
            selection=RunSelection(mode="recent", recent_count=72),
            commit_checkpoint=False,
        )

        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(_targets(72)))

        assert len(email.messages) == 2
        assert record.analyzed == 72
        assert record.email_sent is False
        assert record.status == "partial"

    @pytest.mark.asyncio
    async def test_archive_only_run_analyses_without_sending_email(self):
        target = _targets(1)
        email = _FakeEmailService()
        archive = _FakeArchiveService()
        record = RunRecord(
            run_id="archive-only",
            since=datetime(2026, 7, 1, tzinfo=UTC),
            send_email=False,
        )

        await execute_run(record, _FakeAnalyzer(), email, _FakeParser(target), archive)

        assert record.status == "completed"
        assert record.analyzed == 1
        assert record.archived == 1
        assert record.email_sent is False
        assert email.calls == []

    @pytest.mark.asyncio
    async def test_a_failing_update_does_not_pin_the_watermark(self):
        # A permanently broken update must not block the window forever.
        targets = _targets(3)
        record = RunRecord(run_id="r3", since=datetime(2026, 7, 1, tzinfo=UTC))
        await execute_run(
            record, _FakeAnalyzer(fail_ids={"u0"}), _FakeEmailService(), _FakeParser(targets)
        )
        assert record.failed == 1
        assert record.analyzed == 2
        assert record.watermark == targets[-1].published_date

    @pytest.mark.asyncio
    async def test_dry_run_skips_analysis_and_email(self):
        targets = _targets(2)
        record = RunRecord(run_id="r4", since=datetime(2026, 7, 1, tzinfo=UTC), dry_run=True)
        analyzer = _FakeAnalyzer()
        email = _FakeEmailService()
        await execute_run(record, analyzer, email, _FakeParser(targets))

        assert record.status == "completed"
        assert record.total == 2
        assert record.deferred == 2
        assert analyzer.seen == []
        assert email.calls == []

    @pytest.mark.asyncio
    async def test_feed_failure_marks_the_run_failed(self):
        class _BrokenParser:
            async def get_updates(self):
                raise RuntimeError("feed down")

        record = RunRecord(run_id="r5")
        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _BrokenParser())
        assert record.status == "failed"
        assert "feed down" in record.error

    @pytest.mark.asyncio
    async def test_to_dict_is_serializable_and_secret_free(self):
        record = RunRecord(run_id="r6", since=datetime(2026, 8, 1, tzinfo=UTC))
        payload = record.to_dict()
        assert payload["run_id"] == "r6"
        assert payload["since"] == "2026-08-01T00:00:00+00:00"
        assert payload["send_email"] is True
        assert "api_key" not in payload


class _RecordingCheckpointStore:
    """Checkpoint double that records what the orchestrator asks of it."""

    def __init__(self, stored=None, fail=False):
        self.stored = stored
        self.fail = fail
        self.advanced: list[datetime] = []

    async def get(self):
        if self.fail:
            raise RuntimeError("blob unreachable")
        return self.stored

    async def advance(self, watermark):
        if self.fail:
            raise RuntimeError("blob unreachable")
        self.advanced.append(watermark)
        self.stored = watermark
        return True


class TestCheckpointIntegration:
    """The durable checkpoint replaces the Automation Variable the runbook owned."""

    @pytest.fixture
    def store(self, monkeypatch):
        def _install(instance):
            monkeypatch.setattr("src.orchestrator.get_checkpoint_store", lambda: instance)
            return instance

        return _install

    @pytest.mark.asyncio
    async def test_a_run_without_since_resumes_from_the_checkpoint(self, store):
        targets = _targets(3)
        store(_RecordingCheckpointStore(stored=targets[0].published_date))
        record = RunRecord(run_id="c1")

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser(targets))

        # The stored instant is exclusive, so the update that produced it is not redone.
        assert record.since == targets[0].published_date
        assert record.total == 2

    @pytest.mark.asyncio
    async def test_completed_run_commits_the_watermark(self, store):
        targets = _targets(3)
        recorder = store(_RecordingCheckpointStore())
        record = RunRecord(run_id="c2", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser(targets))

        assert recorder.advanced == [targets[-1].published_date]
        assert record.checkpoint_committed is True

    @pytest.mark.asyncio
    async def test_dry_run_never_commits(self, store):
        recorder = store(_RecordingCheckpointStore())
        record = RunRecord(run_id="c3", since=datetime(2026, 7, 1, tzinfo=UTC), dry_run=True)

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser(_targets(2)))

        assert recorder.advanced == []
        assert record.checkpoint_committed is False

    @pytest.mark.asyncio
    async def test_manual_selection_never_commits_the_scheduled_checkpoint(self, store):
        recorder = store(_RecordingCheckpointStore())
        record = RunRecord(
            run_id="manual",
            selection=RunSelection(mode="recent", recent_count=1),
            commit_checkpoint=False,
        )

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser(_targets(2)))

        assert recorder.advanced == []
        assert record.checkpoint_committed is False

    @pytest.mark.asyncio
    async def test_an_unreachable_store_does_not_fail_the_run(self, store):
        # Not advancing repeats a window; failing the run would lose the digest.
        store(_RecordingCheckpointStore(fail=True))
        targets = _targets(2)
        record = RunRecord(run_id="c4", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser(targets))

        assert record.status == "completed"
        assert record.checkpoint_committed is False
        assert record.error == ""
        [issue] = record.issues
        assert issue["stage"] == "checkpoint"
        assert "next run re-covers this window: blob unreachable" in issue["message"]

    @pytest.mark.asyncio
    async def test_an_unreadable_store_falls_back_to_the_default_window(self, store):
        store(_RecordingCheckpointStore(fail=True))
        record = RunRecord(run_id="c5")

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser([]))

        assert record.since is not None
        assert record.since > datetime.now(UTC) - timedelta(hours=25)
        [issue] = record.issues
        assert issue["stage"] == "checkpoint"
        assert "fell back to the last 24 hours: blob unreachable" in issue["message"]

    @pytest.mark.asyncio
    async def test_archive_failure_blocks_email_and_checkpoint(self, store):
        targets = _targets(2)
        checkpoint = store(_RecordingCheckpointStore())
        email = _FakeEmailService()
        archive = _FakeArchiveService(fail_ids={"u0"})
        record = RunRecord(
            run_id="archive-failure",
            source="scheduled_digest",
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )

        await execute_run(
            record,
            _FakeAnalyzer(),
            email,
            _FakeParser(targets),
            archive,
        )

        assert record.status == "failed"
        assert record.archive_failed == 1
        assert record.pending == 2
        assert email.calls == []
        assert checkpoint.advanced == []
        assert [issue["stage"] for issue in record.issues] == ["archive"]
        assert record.issues[0]["update_id"] == "u0"
        assert "delivery and checkpoint were withheld: archive unavailable" in (
            record.issues[0]["message"]
        )


class TestRunIssues:
    """A partial or failed run explains itself through redacted, bounded issues."""

    @pytest.mark.asyncio
    async def test_failed_analysis_is_listed_with_the_update_and_cause(self):
        record = RunRecord(run_id="issue-analysis", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(
            record, _FakeAnalyzer(fail_ids={"u0"}), _FakeEmailService(), _FakeParser(_targets(2))
        )

        assert record.status == "partial"
        [issue] = record.to_dict()["issues"]
        assert issue["stage"] == "analysis"
        assert issue["update_id"] == "u0"
        assert issue["update_title"] == "Update 0"
        assert issue["error_type"] == "RuntimeError"
        assert issue["message"] == "analysis exploded"
        assert issue["at"]
        assert record.error.endswith("first issue: [analysis] u0: analysis exploded")

    @pytest.mark.asyncio
    async def test_hosted_agent_identifiers_reach_the_issue(self):
        from src.agent.hosted_client import HostedAgentError

        class _HostedFailure(_FakeAnalyzer):
            async def analyze_update(self, update, scope=None):
                error = HostedAgentError(
                    "Hosted Agent request failed: HTTP 424 (DependencyFailed)",
                    status_code=424,
                    request_id="req-424",
                )
                error.trace_id = "trace-424"
                raise error

        record = RunRecord(run_id="issue-hosted", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(record, _HostedFailure(), _FakeEmailService(), _FakeParser(_targets(1)))

        [analysis, digest] = record.issues
        assert analysis["error_type"] == "HostedAgentError"
        assert analysis["status_code"] == 424
        assert analysis["request_id"] == "req-424"
        assert analysis["trace_id"] == "trace-424"
        assert "DependencyFailed" in analysis["message"]
        assert digest["stage"] == "digest"
        assert "nothing to send" in digest["message"]

    @pytest.mark.asyncio
    async def test_rejected_default_digest_carries_the_transport_reason(self):
        class _RejectingEmail(_FakeEmailService):
            def __init__(self):
                super().__init__(delivered=False)
                self.last_delivery_error = {
                    "error_type": "MailTransportError",
                    "message": "Graph sendMail returned HTTP 403",
                    "status_code": 403,
                }

        record = RunRecord(run_id="issue-delivery", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(record, _FakeAnalyzer(), _RejectingEmail(), _FakeParser(_targets(1)))

        assert record.status == "partial"
        [issue] = record.issues
        assert issue["stage"] == "delivery"
        assert issue["status_code"] == 403
        assert issue["error_type"] == "MailTransportError"
        assert issue["week_range"]
        assert issue["message"] == (
            "Digest for the default recipient was not delivered: Graph sendMail returned HTTP 403"
        )

    @pytest.mark.asyncio
    async def test_subscriber_failures_are_numbered_without_addresses(self, monkeypatch):
        from src.config import Subscriber

        class Configuration:
            async def get_subscribers(self):
                return [
                    Subscriber(email="one@example.com", name="One", language="en"),
                    Subscriber(email="two@example.com", name="Two", language="ko"),
                ]

        class _PerRecipientEmail(_FakeEmailService):
            async def send_digest_report(self, items, **kwargs):
                await super().send_digest_report(items, **kwargs)
                if kwargs["recipient"] == "one@example.com":
                    return False
                raise RuntimeError("Graph rejected two@example.com")

        monkeypatch.setattr("src.error_logging._secret_values", ())
        monkeypatch.setattr("src.orchestrator.get_admin_configuration", lambda: Configuration())
        record = RunRecord(run_id="issue-subscribers", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(record, _FakeAnalyzer(), _PerRecipientEmail(), _FakeParser(_targets(1)))

        issues = record.to_dict()["issues"]
        assert record.status == "partial"
        assert [issue["stage"] for issue in issues] == ["delivery", "delivery"]
        assert "recipient #1 was not delivered" in issues[0]["message"]
        assert "the mail transport reported no delivery" in issues[0]["message"]
        assert issues[1]["message"].startswith("Digest for recipient #2 failed: ")
        assert "@example.com" not in str(issues)
        assert "@example.com" not in record.to_dict()["error"]

    @pytest.mark.asyncio
    async def test_selection_failure_is_recorded_once(self):
        class _BrokenParser:
            async def get_updates(self):
                raise RuntimeError("feed down")

        record = RunRecord(run_id="issue-selection")

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _BrokenParser())

        assert record.status == "failed"
        [issue] = record.issues
        assert issue["stage"] == "selection"
        assert issue["message"] == "Target selection (checkpoint) failed: feed down"

    @pytest.mark.asyncio
    async def test_unexpected_run_failure_becomes_a_run_issue(self, monkeypatch):
        async def _exploding_digest(*_args, **_kwargs):
            raise RuntimeError("digest pipeline crashed")

        monkeypatch.setattr("src.orchestrator._send_digest", _exploding_digest)
        record = RunRecord(run_id="issue-run", since=datetime(2026, 7, 1, tzinfo=UTC))

        await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), _FakeParser(_targets(1)))

        assert record.status == "failed"
        [issue] = record.issues
        assert issue["stage"] == "run"
        assert issue["error_type"] == "RuntimeError"
        assert issue["message"] == "digest pipeline crashed"

    def test_issue_list_is_capped_and_counts_the_overflow(self):
        record = RunRecord(run_id="issue-cap")

        for index in range(MAX_RUN_ISSUES + 5):
            record.add_issue("analysis", f"failure {index}", update_id=f"u{index}")

        payload = record.to_dict()
        assert len(payload["issues"]) == MAX_RUN_ISSUES
        assert payload["issues_dropped"] == 5
        assert payload["issues"][-1]["message"] == f"failure {MAX_RUN_ISSUES - 1}"

    def test_issue_fields_are_redacted_and_bounded(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr("src.error_logging._secret_values", ())
        record = RunRecord(run_id="issue-redaction")

        record.add_issue(
            "delivery",
            "Failure for user@example.com; api_key=private-key " + "x" * 2000,
            update_title="t" * 1000,
            status_code="403",  # type: ignore[arg-type]
        )

        [issue] = record.to_dict()["issues"]
        assert "user@example.com" not in issue["message"]
        assert "private-key" not in issue["message"]
        assert len(issue["message"]) <= 500
        assert len(issue["update_title"]) <= 200
        assert issue["status_code"] is None
