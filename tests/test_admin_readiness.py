"""Tests for the lightweight Admin operational readiness checklist."""

import pytest

from src.admin.readiness import AdminReadinessCollector, safe_url, secret_state, url_host
from src.config import Settings

KV_REFERENCE = "@Microsoft.KeyVault(SecretUri=https://kv.vault.azure.net/secrets/api-key)"
LOGIC_APP_URL = (
    "https://la-mail.azurewebsites.net/api/send-mail/triggers/manual/invoke"
    "?api-version=2022-05-01&sp=%2Ftriggers&sv=1.0&sig=SECRETSIG"
)


def _settings(**overrides) -> Settings:
    values = {
        "azure_tenant_id": "tenant",
        "azure_client_id": "identity",
        "foundry_project_endpoint": "https://account.services.ai.azure.com/api/projects/project",
        "checkpoint_blob_url": "https://acct.blob.core.windows.net/azbrief/state/checkpoint.json",
        "archive_file_path": "archive",
        "archive_ui_enabled": True,
        "mail_enabled": True,
        "email_sender_address": "sender@example.com",
        "azbrief_key_vault_references": None,
        "api_key": "secret",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class Configuration:
    configured = True
    environment_only = False

    async def get_subscribers(self):
        return [object()]

    async def get_organization(self):
        return "Contoso runs payments."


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
        settings=_settings(foundry_project_endpoint=None, mail_enabled=False),
        configuration=Configuration(),
        runtime_ready=lambda: False,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}

    assert report.ok is False
    assert checks["foundry_endpoint"].ok is False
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


@pytest.mark.asyncio
async def test_password_mode_treats_unset_api_key_as_optional_while_failing_unresolved_kv():
    report = await AdminReadinessCollector(
        settings=_settings(auth_provider="password", api_key=""),
        configuration=Configuration(),
        runtime_ready=lambda: True,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}
    assert checks["api_key"].ok is True
    assert checks["api_key"].detail == "Optional (password mode)"
    assert report.ok is True

    report_unresolved = await AdminReadinessCollector(
        settings=_settings(
            auth_provider="password",
            api_key="@Microsoft.KeyVault(SecretUri=https://kv.vault.azure.net/secrets/api-key)",
        ),
        configuration=Configuration(),
        runtime_ready=lambda: True,
    ).collect()
    checks_unresolved = {
        check.id: check for section in report_unresolved.sections for check in section.checks
    }
    assert checks_unresolved["api_key"].ok is False
    assert "unresolved" in checks_unresolved["api_key"].detail.lower()


def test_value_helpers_never_echo_credentials():
    assert safe_url("https://user:pw@acct.blob.core.windows.net:8443/c/b.json?sv=1&sig=X#f") == (
        "https://acct.blob.core.windows.net:8443/c/b.json"
    )
    assert safe_url("relative/path?sig=X") == "relative/path"
    assert safe_url("//user:pw@acct.blob.core.windows.net/c/b.json") == "Invalid URL"
    assert safe_url("DefaultEndpointsProtocol=https;AccountKey=hidden") == "Invalid URL"
    assert safe_url(KV_REFERENCE) == "Key Vault reference (unresolved)"
    assert safe_url(None) == ""
    assert url_host(LOGIC_APP_URL) == "la-mail.azurewebsites.net"
    assert url_host(KV_REFERENCE) == "Key Vault reference (unresolved)"
    assert secret_state("") == "Not set"
    assert secret_state(KV_REFERENCE) == "Key Vault reference unresolved"
    assert secret_state("super-secret") == "Configured (secret hidden)"


@pytest.mark.asyncio
async def test_each_check_shows_its_configured_value_without_secrets():
    report = await AdminReadinessCollector(
        settings=_settings(
            checkpoint_blob_url=(
                "https://acct.blob.core.windows.net/azbrief/state/checkpoint.json?sv=1&sig=CKSIG"
            ),
            mail_logic_app_url=LOGIC_APP_URL,
            mail_logic_app_audience="api://relay",
            email_recipient_address="",
            api_key="super-secret-api-key",
        ),
        configuration=Configuration(),
        runtime_ready=lambda: True,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}

    assert checks["foundry_endpoint"].value == (
        "https://account.services.ai.azure.com/api/projects/project"
    )
    assert checks["foundry_model"].value == "gpt-6-luna"
    assert checks["organization_profile"].value == "22 characters"
    assert checks["azure_identity"].value == (
        "tenant tenant · every readable subscription · managed identity identity"
    )
    assert checks["checkpoint_store"].value == (
        "Blob https://acct.blob.core.windows.net/azbrief/state/checkpoint.json"
    )
    assert checks["archive_store"].value == "File archive · UI enabled"
    assert checks["email_delivery"].value == (
        "MAIL_ENABLED=true · Logic App relay la-mail.azurewebsites.net · "
        "audience api://relay · 1 subscribers"
    )
    assert checks["api_key"].value == "API_KEY Configured (secret hidden)"
    assert all(check.value for check in checks.values())
    dumped = report.model_dump_json()
    for secret in ("SECRETSIG", "CKSIG", "sig=", "/api/send-mail", "super-secret-api-key"):
        assert secret not in dumped
    assert not report.mail_test_available


@pytest.mark.asyncio
async def test_resolved_vault_and_test_mail_settings_are_visible_without_secret_or_recipient():
    report = await AdminReadinessCollector(
        settings=_settings(
            azbrief_key_vault_references=(
                '{"MAIL_LOGIC_APP_URL":"@Microsoft.KeyVault(VaultName=kv-azb;SecretName=mail-url)"}'
            ),
            mail_logic_app_url=LOGIC_APP_URL,
            email_recipient_address="operator@example.org",
        ),
        configuration=Configuration(),
        runtime_ready=lambda: True,
    ).collect()
    checks = {check.id: check for section in report.sections for check in section.checks}
    assert checks["key_vault"].value == "kv-azb.vault.azure.net · MAIL_LOGIC_APP_URL"
    assert report.mail_test_available
    for private in ("operator@example.org", "SECRETSIG", "mail-url"):
        assert private not in report.model_dump_json()
