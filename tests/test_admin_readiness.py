"""Tests for the lightweight Admin operational readiness checklist."""

import pytest

from src.admin.readiness import AdminReadinessCollector
from src.config import Settings


def _settings(**overrides) -> Settings:
    values = {
        "azure_tenant_id": "tenant",
        "azure_subscription_id": "subscription",
        "azure_client_id": "identity",
        "foundry_project_endpoint": "https://account.services.ai.azure.com/api/projects/project",
        "foundry_hosted_agent_name": "hosted",
        "checkpoint_blob_url": "https://acct.blob.core.windows.net/azbrief/state/checkpoint.json",
        "archive_file_path": "archive",
        "archive_ui_enabled": True,
        "mail_enabled": True,
        "email_sender_address": "sender@example.com",
        "api_key": "secret",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class Configuration:
    configured = True
    environment_only = False

    async def get_subscribers(self):
        return [object()]


@pytest.mark.asyncio
async def test_environment_settings_are_ready_without_writable_admin_storage():
    class EnvironmentConfiguration(Configuration):
        configured = False
        environment_only = True

    report = await AdminReadinessCollector(
        settings=_settings(admin_configuration_source="environment"),
        configuration=EnvironmentConfiguration(),
        runtime_ready=lambda: True,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}

    assert checks["admin_configuration"].ok is True
    assert checks["admin_configuration"].detail == "Environment-only · 1 subscribers"
    assert report.ok is True


@pytest.mark.asyncio
async def test_readiness_report_is_green_when_every_dependency_is_ready():
    report = await AdminReadinessCollector(
        settings=_settings(),
        configuration=Configuration(),
        runtime_ready=lambda: True,
    ).collect()

    assert report.ok is True
    assert report.ready == report.total
    assert [section.id for section in report.sections] == ["foundry", "storage"]


@pytest.mark.asyncio
async def test_readiness_report_keeps_partial_failures_actionable():
    report = await AdminReadinessCollector(
        settings=_settings(foundry_hosted_agent_name=None, mail_enabled=False),
        configuration=Configuration(),
        runtime_ready=lambda: False,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}

    assert report.ok is False
    assert checks["hosted_agent"].ok is False
    assert checks["orchestrator_runtime"].ok is False
    assert checks["email_delivery"].ok is False
    assert "MAIL_ENABLED" in checks["email_delivery"].action
    assert all(check.action for check in checks.values() if not check.ok)


@pytest.mark.asyncio
async def test_configuration_read_errors_do_not_abort_the_report():
    class BrokenConfiguration(Configuration):
        async def get_subscribers(self):
            raise RuntimeError("blob unreachable")

    report = await AdminReadinessCollector(
        settings=_settings(),
        configuration=BrokenConfiguration(),
        runtime_ready=lambda: True,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}

    assert report.ok is False
    assert checks["admin_configuration"].ok is False
    assert "RuntimeError" in checks["admin_configuration"].detail
