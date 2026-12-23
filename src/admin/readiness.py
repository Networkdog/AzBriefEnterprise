"""Lightweight operational readiness report for the Admin console.

Evaluates control-plane settings, durable Blob storage, Foundry Hosted Agent
configuration, email delivery, and schedules without requiring management-plane
ARM ``Reader`` permissions or Base64 inventory environment variables.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

from pydantic import BaseModel, Field

from src.admin.configuration import AdminConfigurationManager, get_admin_configuration
from src.config import Settings, get_settings
from src.orchestrator import services_ready
from src.ui.auth import is_unresolved_keyvault_reference


class ReadinessCheck(BaseModel):
    """One actionable readiness assertion."""

    id: str
    name: str
    ok: bool
    detail: str
    action: str = ""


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
    sections: list[ReadinessSection] = Field(default_factory=list)


def _check(
    check_id: str,
    name: str,
    ok: bool,
    detail: str,
    action: str = "",
) -> ReadinessCheck:
    return ReadinessCheck(
        id=check_id,
        name=name,
        ok=ok,
        detail=detail,
        action="" if ok else action,
    )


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
        """Collect all readiness checks without external ARM calls."""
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
        recipient_ok = bool((settings.email_recipient_address or "").strip() or subscriber_count)
        logic_app_url = (getattr(settings, "mail_logic_app_url", None) or "").strip()
        logic_app_unresolved = is_unresolved_keyvault_reference(logic_app_url)
        sender_configured = bool((settings.email_sender_address or "").strip())
        email_ok = bool(
            settings.mail_enabled
            and not logic_app_unresolved
            and (bool(logic_app_url) or sender_configured)
            and recipient_ok
        )
        if logic_app_unresolved:
            email_detail = "MAIL_LOGIC_APP_URL Key Vault reference is unresolved"
        elif email_ok and logic_app_url:
            email_detail = f"Shared Logic App relay enabled · {subscriber_count} subscribers"
        elif email_ok:
            email_detail = f"Graph sendMail enabled · {subscriber_count} subscribers"
        else:
            email_detail = "MAIL_ENABLED, sender/Logic App URL, or recipient/subscribers not configured"

        api_key_raw = (settings.api_key or "").strip()
        api_key_unresolved = is_unresolved_keyvault_reference(api_key_raw)
        api_key_optional = (
            getattr(settings, "auth_provider", "entra") == "password" and not api_key_raw
        )
        api_key_ok = (bool(api_key_raw) and not api_key_unresolved) or api_key_optional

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
                    ),
                    _check(
                        "hosted_agent",
                        "Hosted Agent target",
                        bool(settings.use_hosted_agent),
                        settings.foundry_hosted_agent_name or "Not configured",
                        "Set FOUNDRY_HOSTED_AGENT_NAME to the deployed Hosted Agent name.",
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
                            f"Managed identity {settings.azure_client_id or 'default'}"
                            if identity_ok
                            else f"Missing: {', '.join(identity_missing)}"
                        ),
                        "Set AZURE_TENANT_ID and AZURE_SUBSCRIPTION_ID.",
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
            sections=sections,
        )


async def collect_admin_readiness() -> ReadinessReport:
    """Collect a fresh report for one authenticated Admin request."""
    return await AdminReadinessCollector().collect()
