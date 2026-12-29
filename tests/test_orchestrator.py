"""Digest runs: selection, isolation of failures, delivery per week, and the checkpoint."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from structlog.contextvars import bound_contextvars, get_contextvars

from src.agent.foundry import FoundryAgentError
from src.archive.models import ArchiveReceipt
from src.config import get_settings
from src.email.digest import DigestItem
from src.orchestrator import (
    MAX_RUN_ISSUES,
    RunRecord,
    RunSelection,
    RunStore,
    _filter_updates,
    _WatermarkCursor,
    execute_run,
    parse_iso_utc,
)
from src.rss.parser import AzureUpdate
from tests.conftest import make_report, make_update

UTC = timezone.utc
UTC_MIN = datetime(2020, 1, 1, tzinfo=UTC)
UTC_MAX = datetime(2030, 1, 1, tzinfo=UTC)


def _update(index: int, published: datetime | None) -> AzureUpdate:
    return make_update(f"u{index}", title=f"Update {index}", published_date=published)


def _targets(count: int) -> list[AzureUpdate]:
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

    def test_an_open_update_of_the_same_time_stays_ahead_of_the_watermark(self):
        shared = datetime(2026, 8, 2, tzinfo=UTC)
        targets = [*_targets(1), *(_update(number, shared) for number in (1, 2, 3))]
        cursor = _WatermarkCursor(targets)
        for number in (0, 1, 2):
            cursor.finish(number)
        assert _filter_updates(targets, cursor.watermark) == targets[1:]
        cursor.finish(3)
        assert cursor.watermark == shared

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
    """Feed double that records which lookup a selector used."""

    def __init__(self, updates):
        self._updates = updates
        self.calls: list[tuple] = []

    async def get_updates(self):
        self.calls.append(("feed",))
        return self._updates

    async def get_updates_since(self, since):
        self.calls.append(("since", since))
        return self._updates

    async def get_updates_by_date_range(self, start_date, end_date):
        self.calls.append(("date_range", start_date, end_date))
        return self._updates

    async def fetch_update_by_id(self, update_id):
        self.calls.append(("update_id", update_id))
        return self._updates[0] if self._updates else None

    async def find_update(self, url):
        self.calls.append(("update_url", url))
        return self._updates[0]


class _FakeAnalyzer:
    """Analyzer stub; ``fail_ids`` makes specific updates raise."""

    def __init__(self, fail_ids=(), error: Exception | None = None):
        self.fail_ids = set(fail_ids)
        self.error = error or RuntimeError("analysis exploded")
        self.seen: list[str] = []

    async def analyze_update(self, update):
        self.seen.append(update.id)
        if update.id in self.fail_ids:
            raise self.error
        return make_report(update.id)

    async def rate_for_role(self, reports, subscriber):
        return {}


class _FakeEmailService:
    def __init__(self, delivered: bool = True, error: dict | None = None):
        self.messages: list[tuple[str, list[DigestItem]]] = []
        self.delivered = delivered
        self.last_delivery_error = error

    async def send_digest(self, items, *, date_range="", recipient="", language=""):
        self.messages.append((date_range, list(items)))
        return self.delivered

    @property
    def weeks(self) -> list[tuple[str, list[str]]]:
        return [(week, [item.update.id for item in items]) for week, items in self.messages]


class _FakeArchiveService:
    configured = True

    def __init__(self, events=None, fail_ids=()):
        self.events = events if events is not None else []
        self.fail_ids = set(fail_ids)
        self.sources: list[tuple[str, str]] = []

    async def archive_report(self, update, _report, source, run_id=""):
        self.events.append(f"archive:{update.id}")
        self.sources.append((source.value, run_id))
        if update.id in self.fail_ids:
            raise RuntimeError("archive unavailable")
        archive_id = f"8211694095999-{int(update.id[1:]) + 1:032x}"
        return ArchiveReceipt(archived=True, archive_id=archive_id, object_name="entries/x.json")

    def detail_url(self, archive_id):
        return f"https://archive.example/{archive_id}"


class _RecordingCheckpointStore:
    """Checkpoint double that records what the orchestrator asks of it."""

    configured = True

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


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    monkeypatch.setenv("AZURE_TENANT_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv("SUBSCRIBERS", "")
    monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "1")
    for name in ("CHECKPOINT_BLOB_URL", "CHECKPOINT_FILE_PATH", "ADMIN_CONFIG_BLOB_URL"):
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()


@pytest.fixture
def checkpoint(monkeypatch):
    """Install a checkpoint store double."""

    def _install(**options) -> _RecordingCheckpointStore:
        store = _RecordingCheckpointStore(**options)
        monkeypatch.setattr("src.orchestrator.get_checkpoint_store", lambda: store)
        return store

    return _install


def _record(**values) -> RunRecord:
    defaults = {"run_id": "run", "since": datetime(2026, 7, 1, tzinfo=UTC)}
    return RunRecord(**{**defaults, **values})


async def _run(updates, record=None, analyzer=None, email=None, archive=None) -> tuple:
    record = record or _record()
    analyzer, email = analyzer or _FakeAnalyzer(), email or _FakeEmailService()
    await execute_run(record, analyzer, email, _FakeParser(updates), archive)
    return record, analyzer, email


class TestSelection:
    def test_update_url_selector_accepts_localized_azure_update_paths(self):
        url = "https://azure.microsoft.com/ko-kr/updates/example-update/"
        assert RunSelection(mode="update_url", update_url=url).mode == "update_url"

    @pytest.mark.parametrize("recent_count", [None, 0, -1])
    def test_recent_selector_requires_positive_count(self, recent_count):
        with pytest.raises(ValueError, match="recent_count must be at least 1"):
            RunSelection(mode="recent", recent_count=recent_count)

    @pytest.mark.asyncio
    async def test_recent_selects_the_newest_updates_and_works_oldest_first(self):
        record = _record(selection=RunSelection(mode="recent", recent_count=3))
        record, analyzer, _ = await _run(list(reversed(_targets(8))), record)
        assert analyzer.seen == ["u5", "u6", "u7"]
        assert (record.status, record.total, record.analyzed) == ("completed", 3, 3)

    @pytest.mark.asyncio
    async def test_each_selector_uses_its_own_lookup(self):
        start, end = datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 15, tzinfo=UTC)
        url = "https://azure.microsoft.com/en-us/updates?id=12345"
        for selection, call in (
            (
                RunSelection(mode="date_range", start_date=start, end_date=end),
                ("date_range", start, end),
            ),
            (RunSelection(mode="update_id", update_id="12345"), ("update_id", "12345")),
            (RunSelection(mode="update_url", update_url=url), ("update_url", url)),
        ):
            parser = _FakeParser(_targets(1))
            record = _record(selection=selection)
            await execute_run(record, _FakeAnalyzer(), _FakeEmailService(), parser)
            assert parser.calls == [call]
            assert record.status == "completed"

    @pytest.mark.asyncio
    async def test_a_selector_without_a_match_fails_with_one_issue(self):
        record = _record(selection=RunSelection(mode="update_id", update_id="1"))
        record, _, email = await _run([], record)
        assert record.status == "failed"
        assert [issue["stage"] for issue in record.issues] == ["selection"]
        assert "No Azure Updates matched selector 'update_id'" in record.error
        assert email.messages == []


class TestExecuteRun:
    @pytest.mark.asyncio
    async def test_reports_are_archived_before_the_digest_and_the_checkpoint(self, checkpoint):
        events: list[str] = []
        store = checkpoint()

        class Mail(_FakeEmailService):
            async def send_digest(self, items, **options):
                events.append("email")
                assert all(item.archive_url for item in items)
                assert store.advanced == []
                return await super().send_digest(items, **options)

        targets = _targets(2)
        archive = _FakeArchiveService(events)
        record, _, _ = await _run(targets, email=Mail(), archive=archive)

        assert events == ["archive:u0", "archive:u1", "email"]
        assert archive.sources == [("scheduled_digest", "run")] * 2
        assert store.advanced == [targets[-1].published_date]
        assert (record.archived, record.relevant, record.email_sent) == (2, 2, True)
        assert record.status == "completed" and record.checkpoint_committed

    @pytest.mark.asyncio
    async def test_one_digest_is_sent_per_publication_week_in_utc(self):
        updates = [
            _update(0, datetime(2026, 12, 28, 1, tzinfo=timezone(timedelta(hours=9)))),
            _update(1, datetime(2026, 12, 31, tzinfo=UTC)),
            _update(2, datetime(2027, 1, 3, 23, 59)),
            _update(3, datetime(2027, 1, 4, tzinfo=UTC)),
            _update(4, None),
        ]
        record = _record(
            selection=RunSelection(mode="date_range", start_date=UTC_MIN, end_date=UTC_MAX)
        )
        _, _, email = await _run(updates, record)
        assert email.weeks == [
            ("2026-12-21 ~ 2026-12-27", ["u0"]),
            ("2026-12-28 ~ 2027-01-03", ["u1", "u2"]),
            ("2027-01-04 ~ 2027-01-10", ["u3"]),
            ("", ["u4"]),
        ]

    @pytest.mark.asyncio
    async def test_a_failed_update_is_listed_in_the_digest_and_does_not_block_the_window(
        self, checkpoint
    ):
        store = checkpoint()
        targets = _targets(3)
        record, _, email = await _run(targets, analyzer=_FakeAnalyzer(fail_ids={"u0"}))

        [(_, items)] = email.messages
        assert [(item.update.id, item.report is None) for item in items] == [
            ("u0", True),
            ("u1", False),
            ("u2", False),
        ]
        assert store.advanced == [targets[-1].published_date]
        assert (record.status, record.failed, record.analyzed) == ("partial", 1, 2)

    @pytest.mark.asyncio
    async def test_an_outage_stops_the_run_and_leaves_its_updates_for_the_next_one(
        self, checkpoint
    ):
        store = checkpoint()
        targets = _targets(10)
        analyzer = _FakeAnalyzer(fail_ids={target.id for target in targets[2:]})
        record, _, email = await _run(targets, analyzer=analyzer)

        assert analyzer.seen == ["u0", "u1", "u2", "u3", "u4"]
        assert [issue["stage"] for issue in record.issues] == ["analysis"] * 3 + ["halted"]
        assert "5 update(s) were not started" in record.issues[-1]["message"]
        assert store.advanced == [targets[1].published_date]
        assert (record.status, record.failed, record.pending) == ("partial", 3, 8)
        assert email.weeks[0][1] == ["u0", "u1"]
        assert "first issue: [analysis] u2: analysis exploded" in record.error

    @pytest.mark.asyncio
    async def test_a_late_success_disproves_an_outage(self, monkeypatch):
        monkeypatch.setenv("MAX_CONCURRENT_ANALYSES", "3")
        get_settings.cache_clear()
        third_failure = asyncio.Event()

        class Analyzer(_FakeAnalyzer):
            async def analyze_update(self, update):
                if update.id == "u0":
                    await third_failure.wait()
                if update.id == "u3":
                    third_failure.set()
                return await super().analyze_update(update)

        record, analyzer, _ = await _run(
            _targets(20), analyzer=Analyzer(fail_ids={"u1", "u2", "u3"})
        )
        assert len(analyzer.seen) == 20
        assert (record.analyzed, record.failed, record.pending) == (17, 3, 0)

    @pytest.mark.asyncio
    async def test_an_exhausted_time_budget_defers_the_rest(self, checkpoint, monkeypatch):
        store = checkpoint()
        clock = iter(range(0, 100_000, 40))
        monkeypatch.setattr("src.orchestrator.time.monotonic", lambda: next(clock))
        monkeypatch.setenv("RUN_TIME_BUDGET_S", "300")
        get_settings.cache_clear()
        targets = _targets(20)
        record, analyzer, _ = await _run(targets)

        assert 0 < len(analyzer.seen) < 20
        assert record.deferred == 20 - len(analyzer.seen) == record.pending
        assert store.advanced == [targets[len(analyzer.seen) - 1].published_date]
        assert [issue["stage"] for issue in record.issues] == ["deferred"]
        assert record.status == "partial"

    @pytest.mark.asyncio
    async def test_an_archive_failure_stops_delivery_checkpoint_and_further_analysis(
        self, checkpoint
    ):
        store = checkpoint()
        archive = _FakeArchiveService(fail_ids={"u1"})
        record, analyzer, email = await _run(_targets(10), archive=archive)

        assert record.status == "failed"
        assert (record.archived, record.archive_failed) == (1, 1)
        assert analyzer.seen == ["u0", "u1"]
        assert email.messages == [] and store.advanced == []
        [issue] = record.issues
        assert (issue["stage"], issue["update_id"]) == ("archive", "u1")
        assert issue["message"] == "Archive write failed: archive unavailable"

    @pytest.mark.asyncio
    async def test_runs_without_email_or_analysis_do_exactly_that(self, checkpoint):
        store = checkpoint()
        record, analyzer, email = await _run(_targets(2), _record(dry_run=True))
        assert (record.status, record.total, record.deferred) == ("completed", 2, 2)
        assert analyzer.seen == [] and email.messages == [] and store.advanced == []

        record, _, email = await _run(_targets(2), _record(send_email=False))
        assert (record.status, record.analyzed, record.email_sent) == ("completed", 2, False)
        assert email.messages == []

        record, _, email = await _run([])
        assert (record.status, record.total, record.error) == ("completed", 0, "")

    @pytest.mark.asyncio
    async def test_a_rejected_week_does_not_stop_the_next_one(self):
        class Mail(_FakeEmailService):
            async def send_digest(self, items, **options):
                await super().send_digest(items, **options)
                if len(self.messages) == 1:
                    raise RuntimeError("synthetic failure")
                return True

        record, _, email = await _run(_targets(72), email=Mail())
        assert len(email.messages) == 2
        assert (record.status, record.email_sent) == ("partial", False)
        [issue] = record.issues
        assert issue["message"] == "Digest delivery failed: synthetic failure"
        assert issue["week_range"] == "2026-07-27 ~ 2026-08-02"

    @pytest.mark.asyncio
    async def test_run_context_reaches_child_operations_and_is_restored(self):
        observed = []

        class Analyzer(_FakeAnalyzer):
            async def analyze_update(self, update):
                observed.append(get_contextvars()["run_id"])
                return await super().analyze_update(update)

        with bound_contextvars(run_id="outer"):
            await _run(_targets(1), _record(run_id="inner"), Analyzer())
            assert get_contextvars()["run_id"] == "outer"
        assert observed == ["inner"]


class TestCheckpoint:
    @pytest.mark.asyncio
    async def test_a_run_without_since_resumes_after_the_checkpoint(self, checkpoint):
        targets = _targets(3)
        checkpoint(stored=targets[0].published_date)
        record, analyzer, _ = await _run(targets, _record(since=None))
        assert analyzer.seen == ["u1", "u2"]

    @pytest.mark.asyncio
    async def test_the_first_window_stays_open_until_its_updates_are_explained(self, checkpoint):
        store = checkpoint()
        record, _, _ = await _run([], _record(since=None))
        assert store.advanced == [record.since]

        store = checkpoint()
        updates = [_update(number, datetime.now(UTC)) for number in range(4)]
        outage = _FakeAnalyzer(fail_ids={update.id for update in updates})
        record, _, _ = await _run(updates, _record(since=None), outage)
        assert record.pending == 4 and store.stored == record.since < updates[0].published_date

    @pytest.mark.asyncio
    async def test_a_manual_run_never_moves_the_scheduled_checkpoint(self, checkpoint):
        store = checkpoint()
        for since in (datetime(2026, 7, 1, tzinfo=UTC), None):
            record, _, _ = await _run(_targets(2), _record(since=since, commit_checkpoint=False))
            assert store.advanced == [] and not record.checkpoint_committed

    @pytest.mark.asyncio
    async def test_an_unreachable_store_costs_a_repetition_not_the_digest(self, checkpoint):
        checkpoint(fail=True)
        record, _, email = await _run(_targets(2))
        assert record.status == "completed" and email.messages
        [issue] = record.issues
        assert "next run re-covers this window: blob unreachable" in issue["message"]

        record, _, _ = await _run([], _record(since=None))
        assert record.since > datetime.now(UTC) - timedelta(hours=25)
        assert "covers the last 24 hours" in record.issues[0]["message"]

    @pytest.mark.asyncio
    async def test_a_checkpoint_that_could_not_be_read_stays_where_it_is(self, checkpoint):
        store = checkpoint(stored=datetime(2026, 7, 1, tzinfo=UTC))
        store.get = AsyncMock(side_effect=RuntimeError("blob unreachable"))
        record, analyzer, _ = await _run([_update(1, datetime.now(UTC))], _record(since=None))
        assert analyzer.seen == ["u1"]
        assert store.advanced == [] and not record.checkpoint_committed


class TestRunIssues:
    """A partial or failed run explains itself through redacted, bounded issues."""

    @pytest.mark.asyncio
    async def test_an_issue_carries_the_identifiers_of_the_failed_call(self):
        error = FoundryAgentError(
            "Foundry agent request failed", status_code=429, request_id="req-1", trace_id="t-1"
        )
        record, _, _ = await _run(_targets(1), analyzer=_FakeAnalyzer({"u0"}, error))

        analysis, digest = record.to_dict()["issues"]
        assert analysis["update_title"] == "Update 0"
        assert (analysis["status_code"], analysis["error_type"]) == (429, "FoundryAgentError")
        assert (analysis["request_id"], analysis["trace_id"]) == ("req-1", "t-1")
        assert digest["message"] == "No update was explained, so there was nothing to send."

    @pytest.mark.asyncio
    async def test_a_rejected_digest_carries_the_transport_reason(self):
        error = {
            "error_type": "MailTransportError",
            "message": "Graph sendMail returned HTTP 403",
            "status_code": 403,
        }
        record, _, _ = await _run(
            _targets(1), email=_FakeEmailService(delivered=False, error=error)
        )
        [issue] = record.issues
        assert (issue["stage"], issue["status_code"]) == ("delivery", 403)
        assert issue["message"] == (
            "Digest for the default recipient was not delivered: Graph sendMail returned HTTP 403"
        )

    def test_the_list_is_capped_and_counts_the_overflow(self):
        record = _record()
        for index in range(MAX_RUN_ISSUES + 5):
            record.add_issue("analysis", f"failure {index}")
        payload = record.to_dict()
        assert len(payload["issues"]) == MAX_RUN_ISSUES
        assert payload["issues_dropped"] == 5

    def test_fields_are_redacted_and_bounded(self, monkeypatch):
        monkeypatch.setattr("src.error_logging._secret_values", ())
        record = _record(error="Failure for user@example.com; api_key=private-key")
        record.add_issue(
            "delivery",
            "Failure for user@example.com; api_key=private-key " + "x" * 2000,
            update_title="t" * 1000,
            status_code="403",  # type: ignore[arg-type]
        )
        payload = record.to_dict()
        [issue] = payload["issues"]
        for text in (payload["error"], issue["message"]):
            assert "user@example.com" not in text and "private-key" not in text
        assert len(issue["message"]) <= 500 and len(issue["update_title"]) <= 200
        assert issue["status_code"] is None
