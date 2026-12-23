"""Lightweight operational readiness report for the Admin console.

Evaluates control-plane settings, durable Blob storage, Foundry Hosted Agent
configuration, email delivery, and schedules without requiring management-plane
ARM ``Reader`` permissions or Base64 inventory environment variables.

Every check also reports the *effective configured value* so an operator can
compare it with the intended deployment. Values never include secrets: URL
query strings and fragments (SAS signatures) are removed, the Logic App relay
is reduced to its host, and secret settings are shown only as their state.
Configuration presence is not connectivity; ``src.admin.diagnostics`` performs
the live probes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field

from src.admin.configuration import AdminConfigurationManager, get_admin_configuration
from src.admin.diagnostics import (
    deployment_vault_references,
    has_test_recipient,
    parse_keyvault_reference,
    url_host,
    valid_relay_url,
)
from src.config import Settings, get_settings
from src.orchestrator import services_ready
from src.services.admin_config import resolve_admin_config_location
from src.ui.auth import is_unresolved_keyvault_reference


class ReadinessCheck(BaseModel):
    """One actionable readiness assertion."""

    id: str
    name: str
    ok: bool
    detail: str
    action: str = ""
    value: str = ""


class ReadinessSection(BaseModel):
    """A group of related readiness assertions."""

    id: str
    title: str
    ok: bool
    checks: list[ReadinessCheck] = Field(default_factory=list)


class ReadinessReport(BaseModel):
    """Complete readiness checklist returned to the Admin console."""

    ok: bool
    ready: int
    total: int
    checked_at: datetime
    mail_test_available: bool = False
    sections: list[ReadinessSection] = Field(default_factory=list)


def _check(
    check_id: str,
    name: str,
    ok: bool,
    detail: str,
    action: str = "",
    value: str = "",
) -> ReadinessCheck:
    return ReadinessCheck(
        id=check_id,
        name=name,
        ok=ok,
        detail=detail,
        action="" if ok else action,
        value=value,
    )


def safe_url(raw: Optional[str]) -> str:
    """Return a URL without credentials, query string, or fragment.

    Args:
        raw: Configured URL, possibly carrying a SAS signature or user info.

    Returns:
        The scheme, host, and path only; unresolved Key Vault references are
        reported as such and never echoed.
    """
    value = (raw or "").strip()
    if not value:
        return ""
    if is_unresolved_keyvault_reference(value):
        return "Key Vault reference (unresolved)"
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return "Invalid URL"
    if not parts.scheme or not parts.hostname:
        if parts.scheme or parts.netloc or any(char in parts.path for char in "@:;="):
            return "Invalid URL"
        return parts.path
    netloc = parts.hostname + (f":{port}" if port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def secret_state(raw: Optional[str]) -> str:
    """Describe a secret setting without revealing any part of it."""
    value = (raw or "").strip()
    if not value:
        return "Not set"
    if is_unresolved_keyvault_reference(value):
        return "Key Vault reference unresolved"
    return "Configured (secret hidden)"


def _join(*parts: str) -> str:
    return " · ".join(part for part in parts if part)


def _section(section_id: str, title: str, checks: list[ReadinessCheck]) -> ReadinessSection:
    return ReadinessSection(
        id=section_id,
        title=title,
        ok=bool(checks) and all(check.ok for check in checks),
        checks=checks,
    )


class AdminReadinessCollector:
    """Evaluate control-plane readiness from live configuration and durable state."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        configuration: Optional[AdminConfigurationManager] = None,
        runtime_ready: Callable[[], bool] = services_ready,
    ) -> None:
        self.settings = settings or get_settings()
        self.configuration = configuration or get_admin_configuration()
        self.runtime_ready = runtime_ready

    async def _load_admin_configuration(self) -> tuple[bool, int, str]:
        if not self.configuration.configured and not self.configuration.environment_only:
            return False, 0, "Durable state storage is not configured."
        try:
            subscribers = await self.configuration.get_subscribers()
            if self.configuration.environment_only:
                return True, len(subscribers), f"Environment-only · {len(subscribers)} subscribers"
            return True, len(subscribers), f"Readable · {len(subscribers)} subscribers"
        except Exception as exc:
            return False, 0, f"Read failed ({type(exc).__name__})"

    async def collect(self) -> ReadinessReport:
        """Collect all readiness checks and their safe values without external ARM calls."""
        settings = self.settings
        admin_config_ok, subscriber_count, admin_config_detail = (
            await self._load_admin_configuration()
        )

        identity_missing = [
            name
            for name, value in (
                ("tenant", settings.azure_tenant_id),
                ("subscription", settings.azure_subscription_id),
            )
            if not value
        ]
        identity_ok = not identity_missing
        checkpoint_ok = bool(settings.checkpoint_blob_url or settings.checkpoint_file_path)
        archive_ok = settings.archive_enabled and settings.archive_ui_enabled
        single_recipient = has_test_recipient(settings)
        recipient_ok = bool(single_recipient or subscriber_count)
        logic_app_url = (getattr(settings, "mail_logic_app_url", None) or "").strip()
        logic_app_unresolved = is_unresolved_keyvault_reference(logic_app_url)
        relay_configured = settings.mail_enabled and valid_relay_url(logic_app_url)
        sender_configured = bool((settings.email_sender_address or "").strip())
        email_ok = bool(
            settings.mail_enabled
            and not logic_app_unresolved
            and (relay_configured if logic_app_url else sender_configured)
            and recipient_ok
        )
        if logic_app_unresolved:
            email_detail = "MAIL_LOGIC_APP_URL Key Vault reference is unresolved"
        elif logic_app_url and settings.mail_enabled and not relay_configured:
            email_detail = "MAIL_LOGIC_APP_URL must be a valid HTTPS callback URL"
        elif email_ok and logic_app_url:
            email_detail = f"Shared Logic App relay enabled · {subscriber_count} subscribers"
        elif email_ok:
            email_detail = f"Graph sendMail enabled · {subscriber_count} subscribers"
        else:
            email_detail = (
                "MAIL_ENABLED, sender/Logic App URL, or recipient/subscribers not configured"
            )

        api_key_raw = (settings.api_key or "").strip()
        api_key_unresolved = is_unresolved_keyvault_reference(api_key_raw)
        api_key_optional = (
            getattr(settings, "auth_provider", "entra") == "password" and not api_key_raw
        )
        api_key_ok = (bool(api_key_raw) and not api_key_unresolved) or api_key_optional
        try:
            bindings = deployment_vault_references(settings)
            for key, raw in (
                ("API_KEY", api_key_raw),
                ("MAIL_LOGIC_APP_URL", logic_app_url),
                ("ADMIN_PASSWORD", settings.admin_password),
            ):
                if raw and is_unresolved_keyvault_reference(raw):
                    bindings[key] = raw
            vault_hosts = {parse_keyvault_reference(raw)[0] for raw in bindings.values()}
            vault_valid = "" not in vault_hosts
        except ValueError:
            vault_valid = False
            vault_hosts = set()
        vault_unresolved = (
            api_key_unresolved
            or logic_app_unresolved
            or (is_unresolved_keyvault_reference(settings.admin_password))
        )
        if not vault_valid:
            vault_value = "Invalid reference metadata"
        elif vault_hosts:
            vault_value = ", ".join(sorted(vault_hosts)) + " · " + ", ".join(sorted(bindings))
        else:
            vault_value = (
                "No references configured"
                if settings.azbrief_key_vault_references
                else "No local metadata · run diagnostics to discover App Service references"
            )

        hosted_value = _join(
            settings.foundry_hosted_agent_name or "",
            (
                f"version {settings.foundry_hosted_agent_version}"
                if settings.foundry_hosted_agent_version
                else ("active version" if settings.foundry_hosted_agent_name else "")
            ),
            (
                f"timeout {settings.foundry_hosted_agent_timeout_s:g}s"
                if settings.foundry_hosted_agent_name
                else ""
            ),
        )
        identity_value = _join(
            f"tenant {settings.azure_tenant_id}" if settings.azure_tenant_id else "",
            (
                f"subscription {settings.azure_subscription_id}"
                if settings.azure_subscription_id
                else ""
            ),
            (
                f"managed identity {settings.effective_managed_identity_client_id}"
                if settings.effective_managed_identity_client_id
                else "credential: DefaultAzureCredential"
            ),
        )
        if settings.checkpoint_blob_url:
            checkpoint_value = f"Blob {safe_url(settings.checkpoint_blob_url)}"
        elif settings.checkpoint_file_path:
            checkpoint_value = f"File {settings.checkpoint_file_path}"
        else:
            checkpoint_value = ""
        try:
            admin_config_kind, admin_config_location = resolve_admin_config_location(settings)
        except ValueError:
            admin_config_kind, admin_config_location = "invalid", ""
        if admin_config_kind == "blob":
            admin_config_store_value = f"Blob {safe_url(admin_config_location)}"
        elif admin_config_kind == "file":
            admin_config_store_value = f"File {admin_config_location}"
        elif admin_config_kind == "invalid":
            admin_config_store_value = "Invalid Blob URL"
        else:
            admin_config_store_value = "No durable backend"
        if self.configuration.environment_only:
            admin_config_value = _join(
                "Environment (SUBSCRIBERS)", f"scheduler state {admin_config_store_value}"
            )
        else:
            admin_config_value = admin_config_store_value
        if settings.archive_blob_container_url:
            archive_backend = f"Blob container {safe_url(settings.archive_blob_container_url)}"
        elif settings.archive_file_path:
            archive_backend = f"File {settings.archive_file_path}"
        else:
            archive_backend = "No backend"
        archive_value = _join(
            archive_backend,
            f"UI {'enabled' if settings.archive_ui_enabled else 'disabled'}",
        )
        if logic_app_url:
            transport_value = _join(
                f"Logic App relay {url_host(logic_app_url)}",
                (
                    f"audience {safe_url(settings.mail_logic_app_audience)}"
                    if settings.mail_logic_app_audience
                    else "SAS only"
                ),
            )
        elif sender_configured:
            transport_value = f"Graph sendMail as {settings.email_sender_address}"
        else:
            transport_value = "No transport"
        email_value = _join(
            f"MAIL_ENABLED={'true' if settings.mail_enabled else 'false'}",
            transport_value,
            f"{subscriber_count} subscribers",
            (
                "default recipient set"
                if single_recipient
                else (
                    "invalid default recipient"
                    if (settings.email_recipient_address or "").strip()
                    else ""
                )
            ),
        )

        sections = [
            _section(
                "foundry",
                "Microsoft Foundry",
                [
                    _check(
                        "foundry_endpoint",
                        "Foundry project endpoint",
                        bool(settings.foundry_project_endpoint),
                        "Configured" if settings.foundry_project_endpoint else "Not configured",
                        "Set FOUNDRY_PROJECT_ENDPOINT.",
                        safe_url(settings.foundry_project_endpoint),
                    ),
                    _check(
                        "hosted_agent",
                        "Hosted Agent target",
                        bool(settings.use_hosted_agent),
                        settings.foundry_hosted_agent_name or "Not configured",
                        "Set FOUNDRY_HOSTED_AGENT_NAME to the deployed Hosted Agent name.",
                        hosted_value,
                    ),
                    _check(
                        "orchestrator_runtime",
                        "Control-plane runtime",
                        self.runtime_ready(),
                        (
                            "Analysis proxy initialized"
                            if self.runtime_ready()
                            else "Services not initialized"
                        ),
                        "Check the web app startup log stream and Hosted Agent settings.",
                        "HostedAgentAnalyzer (no local fallback)",
                    ),
                ],
            ),
            _section(
                "storage",
                "Storage & Delivery",
                [
                    _check(
                        "azure_identity",
                        "Azure tenant and subscription",
                        identity_ok,
                        (
                            f"Managed identity {settings.effective_managed_identity_client_id or 'default'}"
                            if identity_ok
                            else f"Missing: {', '.join(identity_missing)}"
                        ),
                        "Set AZURE_TENANT_ID and AZURE_SUBSCRIPTION_ID.",
                        identity_value,
                    ),
                    _check(
                        "checkpoint_store",
                        "Digest checkpoint",
                        checkpoint_ok,
                        (
                            "Durable backend configured"
                            if checkpoint_ok
                            else "Durable backend not configured"
                        ),
                        "Set CHECKPOINT_BLOB_URL and verify Storage Blob permissions.",
                        checkpoint_value,
                    ),
                    _check(
                        "admin_configuration",
                        "Admin configuration store",
                        admin_config_ok,
                        admin_config_detail,
                        (
                            "Check application settings."
                            if self.configuration.environment_only
                            else "Set ADMIN_CONFIG_BLOB_URL and verify Storage Blob permissions."
                        ),
                        admin_config_value,
                    ),
                    _check(
                        "archive_store",
                        "Analysis Archive",
                        archive_ok,
                        (
                            "Store and UI configured"
                            if archive_ok
                            else "Archive storage or UI is not configured"
                        ),
                        "Check ARCHIVE_BLOB_CONTAINER_URL and ARCHIVE_UI_ENABLED.",
                        archive_value,
                    ),
                    _check(
                        "key_vault",
                        "Key Vault bindings",
                        vault_valid and not vault_unresolved,
                        "Unresolved reference" if vault_unresolved else "Reference configuration",
                        "Check App Service references and run the Key Vault access diagnostic.",
                        vault_value,
                    ),
                    _check(
                        "email_delivery",
                        "Email delivery",
                        email_ok,
                        email_detail,
                        (
                            "Set MAIL_ENABLED=true, configure MAIL_LOGIC_APP_URL (shared Logic App) "
                            "or EMAIL_SENDER_ADDRESS (Graph Mail.Send), and add a subscriber."
                        ),
                        email_value,
                    ),
                    _check(
                        "api_key",
                        "API key",
                        api_key_ok,
                        (
                            "Key Vault reference unresolved"
                            if api_key_unresolved
                            else (
                                "Configured"
                                if api_key_raw
                                else (
                                    "Optional (password mode)"
                                    if api_key_optional
                                    else "Not configured"
                                )
                            )
                        ),
                        "Grant Key Vault Secrets User on the API_KEY secret and restart the app.",
                        f"API_KEY {secret_state(settings.api_key)}",
                    ),
                ],
            ),
        ]

        checks = [check for section in sections for check in section.checks]
        ready = sum(check.ok for check in checks)
        return ReadinessReport(
            ok=bool(checks) and ready == len(checks),
            ready=ready,
            total=len(checks),
            checked_at=datetime.now(timezone.utc),
            mail_test_available=relay_configured and single_recipient,
            sections=sections,
        )


async def collect_admin_readiness() -> ReadinessReport:
    """Collect a fresh report for one authenticated Admin request."""
    return await AdminReadinessCollector().collect()
