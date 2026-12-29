"""Tests for durable Admin-managed subscribers and principals."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from src.admin.configuration import (
    AdminConfigurationEntryExistsError,
    AdminConfigurationEntryNotFoundError,
    AdminConfigurationManager,
    AdminConfigurationProtectedEntryError,
)
from src.config import Subscriber, get_settings
from src.services.admin_config import (
    AdminConfigConflictError,
    AdminConfigNotConfiguredError,
    AdminConfigSnapshot,
    AdminConfigStore,
    BlobAdminConfigStore,
    FileAdminConfigStore,
    _blob_url_from_checkpoint,
    build_admin_config_store,
)


class MemoryStore(AdminConfigStore):
    configured = True

    def __init__(self):
        self.payload = {}
        self.etag = None
        self.write_count = 0
        self.conflict_once = False

    async def read(self):
        return AdminConfigSnapshot(deepcopy(self.payload), self.etag)

    async def write(self, payload, etag):
        if self.conflict_once:
            self.conflict_once = False
            self.etag = "concurrent"
            raise AdminConfigConflictError("retry")
        if etag != self.etag:
            raise AdminConfigConflictError("stale")
        self.payload = deepcopy(payload)
        self.write_count += 1
        self.etag = f"etag-{self.write_count}"
        return self.etag


class HttpResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self.content = json.dumps(self._payload).encode("utf-8")

    def json(self):
        return deepcopy(self._payload)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class HttpClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def get(self, url, headers):
        self.requests.append(("GET", url, headers, None))
        return self.responses.pop(0)

    async def put(self, url, headers, content):
        self.requests.append(("PUT", url, headers, content))
        return self.responses.pop(0)


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch):
    monkeypatch.delenv("SUBSCRIBERS", raising=False)
    monkeypatch.delenv("ADMIN_ALLOWED_PRINCIPALS", raising=False)
    monkeypatch.delenv("ADMIN_CONFIGURATION_SOURCE", raising=False)
    monkeypatch.delenv("AUTOMATIC_RUN_TIMES_UTC", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _configure(monkeypatch, **values):
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_environment_configuration_never_reads_managed_settings(monkeypatch):
    _configure(
        monkeypatch,
        ADMIN_CONFIGURATION_SOURCE="environment",
        SUBSCRIBERS='[{"email":"arm@example.com","name":"ARM"}]',
        ADMIN_ALLOWED_PRINCIPALS="arm-oid",
        AUTOMATIC_RUN_TIMES_UTC='["14:30", "02:00", "14:30"]',
        SCHEDULE_CRON_EXPRESSION="0 2 * * *",
    )
    store = MemoryStore()
    monkeypatch.setattr(store, "read", AsyncMock(side_effect=AssertionError("settings read")))
    manager = AdminConfigurationManager(store, cache_ttl_s=0)

    assert [item.email for item in await manager.get_subscribers()] == ["arm@example.com"]
    assert await manager.get_admin_principals() == {"arm-oid"}
    assert await manager.get_managed_subscriber_emails() == set()
    assert await manager.get_managed_admin_principals() == set()
    assert manager.configured is False
    schedules = await manager.get_automatic_run_schedules(
        datetime(2026, 10, 26, tzinfo=timezone.utc)
    )
    assert [item.time_utc for item in schedules] == ["02:00", "14:30"]
    assert all(not item.managed for item in schedules)
    store.read.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "arguments"),
    [
        ("add_subscriber", (Subscriber(email="new@example.com", name="New"),)),
        ("update_subscriber", ("old@example.com", Subscriber(email="new@example.com", name="New"))),
        ("remove_subscriber", ("old@example.com",)),
        ("add_admin", ("new-oid",)),
        ("remove_admin", ("old-oid",)),
        ("add_automatic_run_time", ("14:30",)),
        ("remove_automatic_run_time", ("14:30",)),
    ],
)
async def test_environment_configuration_rejects_settings_writes(monkeypatch, method, arguments):
    _configure(monkeypatch, ADMIN_CONFIGURATION_SOURCE="environment")
    store = MemoryStore()
    monkeypatch.setattr(store, "read", AsyncMock(side_effect=AssertionError("settings read")))
    manager = AdminConfigurationManager(store, cache_ttl_s=0)

    with pytest.raises(AdminConfigNotConfiguredError, match="read-only"):
        await getattr(manager, method)(*arguments)

    store.read.assert_not_awaited()
    assert store.write_count == 0


@pytest.mark.asyncio
async def test_environment_leases_remain_durable_without_persisting_settings(monkeypatch):
    _configure(
        monkeypatch,
        ADMIN_CONFIGURATION_SOURCE="environment",
        AUTOMATIC_RUN_TIMES_UTC='["14:30"]',
        SCHEDULE_CRON_EXPRESSION="0 2 * * *",
    )
    store = MemoryStore()
    store.payload = {
        "schema_version": "1",
        "subscribers": [{"not": "a subscriber"}],
        "admin_principals": ["foreign-oid"],
        "automatic_run_times_utc": ["14:33"],
    }
    store.conflict_once = True
    first = AdminConfigurationManager(store, cache_ttl_s=0)
    second = AdminConfigurationManager(store, cache_ttl_s=0)
    now = datetime(2026, 10, 26, 14, 33, tzinfo=timezone.utc)

    lease = await first.claim_due_automatic_run(now=now)

    assert lease is not None
    assert lease.schedule_key.startswith("deployment:")
    assert lease.scheduled_for == now.replace(minute=30)
    assert await second.claim_due_automatic_run(now=now) is None
    assert "subscribers" not in store.payload
    assert "admin_principals" not in store.payload
    assert "automatic_run_times_utc" not in store.payload
    assert store.payload["automatic_run_active"] is not None
    await second.release_automatic_run(lease)
    assert store.payload["automatic_run_active"] is None
    assert await first.claim_due_automatic_run(now=now) is None


@pytest.mark.asyncio
async def test_environment_scheduling_fails_without_durable_runtime_state(monkeypatch):
    _configure(
        monkeypatch,
        ADMIN_CONFIGURATION_SOURCE="environment",
        SCHEDULE_CRON_EXPRESSION="0 2 * * *",
    )
    manager = AdminConfigurationManager(AdminConfigStore(), cache_ttl_s=0)

    with pytest.raises(AdminConfigNotConfiguredError):
        await manager.claim_due_automatic_run(now=datetime(2026, 10, 26, 2, 3, tzinfo=timezone.utc))


@pytest.mark.parametrize("source", ["managed", "environment"])
def test_configuration_store_selection_preserves_legacy_and_isolates_runtime(monkeypatch, source):
    _configure(
        monkeypatch,
        ADMIN_CONFIGURATION_SOURCE=source,
        ADMIN_CONFIG_BLOB_URL="https://stlegacy.blob.core.windows.net/state/admin-config.json",
        CHECKPOINT_BLOB_URL="https://stcurrent.blob.core.windows.net/state/checkpoint.json",
    )

    store = build_admin_config_store()

    assert isinstance(store, BlobAdminConfigStore)
    if source == "managed":
        assert store._url == "https://stlegacy.blob.core.windows.net/state/admin-config.json"
    else:
        assert (
            store._url == "https://stcurrent.blob.core.windows.net/state/automatic-run-state.json"
        )


def test_environment_local_runtime_state_ignores_legacy_admin_url(monkeypatch, tmp_path):
    _configure(
        monkeypatch,
        ADMIN_CONFIGURATION_SOURCE="environment",
        ADMIN_CONFIG_BLOB_URL="invalid-legacy-url",
        CHECKPOINT_BLOB_URL="",
        CHECKPOINT_FILE_PATH=str(tmp_path / "checkpoint.json"),
    )

    store = build_admin_config_store()

    assert isinstance(store, FileAdminConfigStore)
    assert store._path == tmp_path / "automatic-run-state.json"


@pytest.mark.parametrize("run_time", ["", "24:00", "12:60", "14:30Z", "noon"])
def test_environment_schedule_times_are_validated_at_settings_load(monkeypatch, run_time):
    _configure(
        monkeypatch,
        ADMIN_CONFIGURATION_SOURCE="environment",
        AUTOMATIC_RUN_TIMES_UTC=json.dumps([run_time]),
    )

    with pytest.raises(ValueError, match="automatic run time"):
        get_settings()


def test_unknown_configuration_source_fails_closed(monkeypatch):
    _configure(monkeypatch, ADMIN_CONFIGURATION_SOURCE="unsupported")

    with pytest.raises(ValueError, match="admin_configuration_source"):
        get_settings()


@pytest.mark.parametrize("subscribers", ["invalid-json", "{}", '[{"email":"missing-name"}]'])
def test_environment_subscriber_errors_are_not_silently_empty(monkeypatch, subscribers):
    _configure(monkeypatch, ADMIN_CONFIGURATION_SOURCE="environment", SUBSCRIBERS=subscribers)

    with pytest.raises(ValueError, match="environment-only SUBSCRIBERS"):
        get_settings()


@pytest.mark.asyncio
async def test_managed_subscribers_merge_with_bootstrap_and_are_mutable(monkeypatch):
    _configure(
        monkeypatch,
        SUBSCRIBERS='[{"email":"base@example.com","name":"Base"}]',
    )
    store = MemoryStore()
    manager = AdminConfigurationManager(store, cache_ttl_s=0)

    added = await manager.add_subscriber(
        Subscriber(
            email="Managed@Example.com",
            name="Managed",
            language="en",
            management_groups=["platform-mg"],
            subscriptions=["11111111-1111-1111-1111-111111111111"],
            resource_groups=["production-rg"],
        )
    )
    subscribers = await manager.get_subscribers()

    assert added.email == "managed@example.com"
    assert added.management_groups == ["platform-mg"]
    assert added.subscriptions == ["11111111-1111-1111-1111-111111111111"]
    assert added.resource_groups == ["production-rg"]
    assert [subscriber.email for subscriber in subscribers] == [
        "base@example.com",
        "managed@example.com",
    ]
    assert await manager.get_managed_subscriber_emails() == {"managed@example.com"}

    updated = await manager.update_subscriber(
        "MANAGED@example.com",
        Subscriber(
            email="renamed@example.com",
            name="Renamed",
            role="Platform owner",
            alert_level="critical_only",
        ),
    )
    assert updated.email == "renamed@example.com"
    assert updated.role == "Platform owner"
    assert [subscriber.email for subscriber in await manager.get_subscribers()] == [
        "base@example.com",
        "renamed@example.com",
    ]

    await manager.remove_subscriber("RENAMED@example.com")
    assert [subscriber.email for subscriber in await manager.get_subscribers()] == [
        "base@example.com"
    ]


@pytest.mark.asyncio
async def test_duplicate_and_bootstrap_subscriber_changes_are_rejected(monkeypatch):
    _configure(
        monkeypatch,
        SUBSCRIBERS='[{"email":"base@example.com","name":"Base"}]',
    )
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)

    with pytest.raises(AdminConfigurationEntryExistsError):
        await manager.add_subscriber(Subscriber(email="BASE@example.com", name="Duplicate"))
    await manager.add_subscriber(Subscriber(email="managed@example.com", name="Managed"))
    with pytest.raises(AdminConfigurationEntryExistsError):
        await manager.update_subscriber(
            "managed@example.com",
            Subscriber(email="base@example.com", name="Collision"),
        )
    with pytest.raises(AdminConfigurationEntryNotFoundError):
        await manager.update_subscriber(
            "missing@example.com",
            Subscriber(email="renamed@example.com", name="Missing"),
        )
    with pytest.raises(AdminConfigurationProtectedEntryError):
        await manager.update_subscriber(
            "base@example.com",
            Subscriber(email="base@example.com", name="Protected"),
        )
    with pytest.raises(AdminConfigurationProtectedEntryError):
        await manager.remove_subscriber("base@example.com")


@pytest.mark.asyncio
async def test_managed_admins_merge_with_bootstrap_and_are_mutable(monkeypatch):
    _configure(monkeypatch, ADMIN_ALLOWED_PRINCIPALS="bootstrap-oid")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)

    assert await manager.add_admin(" Managed-OID ") == "managed-oid"
    assert await manager.get_admin_principals() == {"bootstrap-oid", "managed-oid"}
    assert await manager.get_managed_admin_principals() == {"managed-oid"}

    await manager.remove_admin("MANAGED-OID")
    assert await manager.get_admin_principals() == {"bootstrap-oid"}
    with pytest.raises(AdminConfigurationProtectedEntryError):
        await manager.remove_admin("bootstrap-oid")


@pytest.mark.asyncio
async def test_automatic_run_times_merge_with_protected_deployment_cron(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="0 2 * * *")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)

    added = await manager.add_automatic_run_time("14:30")
    schedules = await manager.get_automatic_run_schedules(
        datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
    )

    assert added.time_utc == "14:30"
    assert [(item.time_utc, item.managed) for item in schedules] == [
        ("02:00", False),
        ("14:30", True),
    ]
    with pytest.raises(AdminConfigurationEntryExistsError):
        await manager.add_automatic_run_time("02:00")
    with pytest.raises(AdminConfigurationProtectedEntryError):
        await manager.remove_automatic_run_time("02:00")

    await manager.remove_automatic_run_time("14:30")
    assert [item.time_utc for item in await manager.get_automatic_run_schedules()] == ["02:00"]


@pytest.mark.asyncio
async def test_due_automatic_run_is_claimed_once_and_released(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="0 2 * * *")
    store = MemoryStore()
    manager = AdminConfigurationManager(store, cache_ttl_s=0)
    await manager.add_automatic_run_time("14:30")
    now = datetime(2026, 9, 1, 14, 33, tzinfo=timezone.utc)

    lease = await manager.claim_due_automatic_run(now=now)

    assert lease is not None
    assert lease.schedule_key.startswith("admin:")
    assert lease.scheduled_for == datetime(2026, 9, 1, 14, 30, tzinfo=timezone.utc)
    assert await manager.claim_due_automatic_run(now=now) is None

    await manager.release_automatic_run(lease)
    assert store.payload["automatic_run_active"] is None
    assert await manager.claim_due_automatic_run(now=now) is None


@pytest.mark.asyncio
async def test_deployment_cron_is_claimable_without_managed_times(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="0 2 * * *")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)

    lease = await manager.claim_due_automatic_run(
        now=datetime(2026, 9, 1, 2, 4, tzinfo=timezone.utc)
    )

    assert lease is not None
    assert lease.schedule_key.startswith("deployment:")


@pytest.mark.asyncio
async def test_a_time_missed_while_the_app_was_down_is_made_up_once(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="0 2 * * *")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)
    await manager.add_automatic_run_time("05:00")
    for hour in (2, 5):
        lease = await manager.claim_due_automatic_run(
            now=datetime(2026, 9, 1, hour, tzinfo=timezone.utc)
        )
        await manager.release_automatic_run(lease)

    back = datetime(2026, 9, 2, 9, 20, tzinfo=timezone.utc)
    lease = await manager.claim_due_automatic_run(now=back)

    assert lease.scheduled_for == datetime(2026, 9, 2, 2, tzinfo=timezone.utc)
    await manager.release_automatic_run(lease)
    # The run at 09:20 covers the announcements of both missed times.
    assert await manager.claim_due_automatic_run(now=back) is None


@pytest.mark.asyncio
async def test_a_run_cut_off_by_a_restart_starts_again_a_limited_number_of_times(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="0 2 * * *")
    store = MemoryStore()
    manager = AdminConfigurationManager(store, cache_ttl_s=0)
    now = datetime(2026, 9, 1, 2, 1, tzinfo=timezone.utc)
    first = await manager.claim_due_automatic_run(now=now)

    assert await manager.claim_due_automatic_run(now=now + timedelta(minutes=14)) is None
    second = await manager.claim_due_automatic_run(now=now + timedelta(minutes=16))
    third = await manager.claim_due_automatic_run(now=now + timedelta(minutes=32))

    assert [lease.starts for lease in (first, second, third)] == [1, 2, 3]
    assert third.scheduled_for == first.scheduled_for
    assert await manager.claim_due_automatic_run(now=now + timedelta(hours=5)) is None
    # The lease belongs to the last start only.
    await manager.release_automatic_run(first)
    assert store.payload["automatic_run_active"] is not None
    tomorrow = await manager.claim_due_automatic_run(now=now + timedelta(days=1))
    assert tomorrow.starts == 1


@pytest.mark.asyncio
async def test_a_running_digest_keeps_its_lease(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="* * * * *")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)
    now = datetime.now(timezone.utc)
    lease = await manager.claim_due_automatic_run(now=now - timedelta(hours=1))

    await manager.renew_automatic_run(lease)

    assert await manager.claim_due_automatic_run(now=now) is None


@pytest.mark.asyncio
async def test_a_new_schedule_waits_for_its_next_time(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="0 2 * * *")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)
    await manager.add_automatic_run_time("05:00")

    installed = datetime(2026, 9, 1, 9, 20, tzinfo=timezone.utc)

    assert await manager.claim_due_automatic_run(now=installed) is None


@pytest.mark.asyncio
async def test_overlapping_crons_consume_the_same_occurrence_once(monkeypatch):
    _configure(monkeypatch, SCHEDULE_CRON_EXPRESSION="30 14 * * 1-5")
    manager = AdminConfigurationManager(MemoryStore(), cache_ttl_s=0)
    await manager.add_automatic_run_time("14:30")
    now = datetime(2026, 9, 1, 14, 33, tzinfo=timezone.utc)

    lease = await manager.claim_due_automatic_run(now=now)
    assert lease is not None
    await manager.release_automatic_run(lease)

    assert await manager.claim_due_automatic_run(now=now) is None


@pytest.mark.asyncio
async def test_mutation_retries_one_etag_conflict():
    store = MemoryStore()
    store.conflict_once = True
    manager = AdminConfigurationManager(store, cache_ttl_s=0)

    await manager.add_admin("managed-oid")

    assert store.write_count == 1
    assert store.payload["admin_principals"] == ["managed-oid"]


def test_admin_blob_is_derived_inside_the_private_state_container():
    assert (
        _blob_url_from_checkpoint(
            "https://stexample.blob.core.windows.net/azbrief-state/checkpoint.json"
        )
        == "https://stexample.blob.core.windows.net/azbrief-state/admin-config.json"
    )

    with pytest.raises(ValueError):
        _blob_url_from_checkpoint("https://attacker.example/azbrief-state/checkpoint.json")


@pytest.mark.asyncio
async def test_blob_store_reads_json_and_etag(monkeypatch):
    client = HttpClient(
        [
            HttpResponse(
                200,
                {"schema_version": "1", "subscribers": [], "admin_principals": []},
                {"ETag": '"etag-1"'},
            )
        ]
    )
    monkeypatch.setattr(
        "src.services.blob_client.httpx.AsyncClient",
        lambda **_kwargs: client,
    )
    store = BlobAdminConfigStore(
        "https://stexample.blob.core.windows.net/azbrief/state/admin-config.json"
    )
    monkeypatch.setattr(store._blob, "token", AsyncMock(return_value="test"))

    snapshot = await store.read()

    assert snapshot.etag == '"etag-1"'
    assert snapshot.payload["schema_version"] == "1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("etag", "expected_header"),
    [(None, ("If-None-Match", "*")), ('"etag-1"', ("If-Match", '"etag-1"'))],
)
async def test_blob_store_uses_conditional_writes(monkeypatch, etag, expected_header):
    client = HttpClient([HttpResponse(201, headers={"ETag": '"etag-2"'})])
    monkeypatch.setattr(
        "src.services.blob_client.httpx.AsyncClient",
        lambda **_kwargs: client,
    )
    store = BlobAdminConfigStore(
        "https://stexample.blob.core.windows.net/azbrief/state/admin-config.json"
    )
    monkeypatch.setattr(store._blob, "token", AsyncMock(return_value="test"))

    result = await store.write({"schema_version": "1"}, etag)

    headers = client.requests[0][2]
    assert headers[expected_header[0]] == expected_header[1]
    assert result == '"etag-2"'


@pytest.mark.asyncio
async def test_blob_store_reports_etag_conflict(monkeypatch):
    client = HttpClient([HttpResponse(412)])
    monkeypatch.setattr(
        "src.services.blob_client.httpx.AsyncClient",
        lambda **_kwargs: client,
    )
    store = BlobAdminConfigStore(
        "https://stexample.blob.core.windows.net/azbrief/state/admin-config.json"
    )
    monkeypatch.setattr(store._blob, "token", AsyncMock(return_value="test"))

    with pytest.raises(AdminConfigConflictError):
        await store.write({"schema_version": "1"}, '"stale"')
