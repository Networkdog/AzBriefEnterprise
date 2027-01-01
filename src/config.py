"""Configuration management for AzBrief Enterprise."""

import json
import os as _os
import re
from functools import lru_cache
from typing import Annotated, Literal, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from src.agent.scope import AnalysisScope
from src.i18n import DEFAULT_LANGUAGE, is_supported, normalize_language, supported_language_codes
from src.services.blob_client import validate_blob_container_url

_SKIP_DOTENV = bool(_os.environ.get("AZBRIEF_SKIP_DOTENV"))
if not _SKIP_DOTENV:
    load_dotenv(override=not _os.environ.get("WEBSITE_SITE_NAME"))

ORGANIZATION_PROFILE_MAX_CHARS = 4_000


def normalize_archive_blob_container_url(value: str) -> str:
    """Validate one Azure Blob container URL before a Storage token can use it."""
    try:
        return validate_blob_container_url(value)
    except ValueError as exc:
        raise ValueError(
            "archive Blob URL must identify one Azure Storage HTTPS container"
        ) from exc


class Subscriber(BaseModel):
    """Subscriber profile for personalized reports.

    Example JSON::

        [{"email": "admin@co.com", "name": "Alice Kim", "role": "Azure Infra Management (VM, Network)", "language": "ko"},
         {"email": "sec@co.com",   "name": "Bob Park", "role": "Security/Compliance",
          "subscriptions": ["sub-id-1"], "focus_services": ["Key Vault", "Defender"], "alert_level": "important_and_above"},
         {"email": "eng@co.com",   "name": "John",   "role": "Cloud Architect", "language": "en"}]
    """

    email: str
    name: str
    role: str = ""
    language: str = DEFAULT_LANGUAGE
    management_groups: list[str] = []  # Management Group IDs (empty = all)
    subscriptions: list[str] = (
        []
    )  # Subscription IDs this subscriber is responsible for (empty = all)
    resource_groups: list[str] = []  # Resource group names (empty = all)
    focus_services: list[str] = []  # Azure services of interest (empty = all)
    alert_level: str = "all"  # "critical_only" | "important_and_above" | "all"

    @field_validator("language")
    @classmethod
    def normalize_subscriber_language(cls, v: str) -> str:
        """Normalize a subscriber's language tag (``ko-KR`` -> ``ko``).

        Unregistered codes are kept rather than rejected: a subscriber may ask
        for a language that has no curated style guide yet, and the registry
        degrades to a generic guide plus fallback labels for it.
        """
        return normalize_language(v)

    @field_validator("management_groups", "subscriptions", "resource_groups", mode="before")
    @classmethod
    def normalize_hierarchy_scope(cls, value, info) -> list[str]:
        """Apply the same fail-closed Azure scope validation to every config source."""
        scope = AnalysisScope(**{info.field_name: value})
        return list(getattr(scope, info.field_name))

    @model_validator(mode="after")
    def validate_hierarchy_scope(self) -> "Subscriber":
        """Preserve parent subscriptions and reject conflicting hierarchy fields."""
        scope = AnalysisScope.from_subscriber(self)
        self.management_groups = list(scope.management_groups)
        self.subscriptions = list(scope.subscriptions)
        self.resource_groups = list(scope.resource_groups)
        return self


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=None if _SKIP_DOTENV else ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Azure Identity
    azure_client_id: Optional[str] = Field(default=None, description="Managed Identity Client ID")
    azbrief_managed_identity_client_id: Optional[str] = Field(
        default=None,
        description="Explicit User-Assigned Managed Identity Client ID alias for KT App Service",
    )
    azbrief_managed_identity_resource_id: Optional[str] = Field(
        default=None,
        description="Explicit User-Assigned Managed Identity ARM resource ID",
    )
    azbrief_key_vault_references: Optional[str] = Field(
        default=None,
        description="Diagnostic JSON map of app setting names to Key Vault references, never values.",
    )
    azure_tenant_id: str = Field(..., description="Azure Tenant ID")
    azbrief_subscription_ids: Optional[str] = Field(
        default=None,
        description=(
            "Comma-separated subscription IDs to inspect. Empty means every subscription the "
            "workload identity can read."
        ),
    )

    # Mail delivery — shared Logic App Standard HTTP relay OR direct Microsoft Graph sendMail
    mail_enabled: bool = Field(
        default=False,
        description=(
            "Enable email delivery through the shared Logic App Standard relay (when "
            "MAIL_LOGIC_APP_URL is set) or direct Microsoft Graph sendMail via Managed Identity. "
            "When False, reports print to the console."
        ),
    )
    mail_logic_app_url: Optional[str] = Field(
        default=None,
        description=(
            "Optional HTTPS callback URL of the shared Logic App Standard mail workflow "
            "(resolved via Key Vault reference). Never logged."
        ),
    )
    mail_logic_app_audience: Optional[str] = Field(
        default=None,
        description=(
            "Optional Microsoft Entra Application ID URI when Easy Auth protects the shared "
            "Logic App trigger."
        ),
    )
    mail_timeout_s: int = Field(
        default=30,
        ge=5,
        le=300,
        description="HTTP timeout for one mail submission (Logic App relay or Microsoft Graph).",
    )
    email_sender_address: Optional[str] = Field(default=None, description="Email sender address")
    email_recipient_address: Optional[str] = Field(
        default=None, description="Email recipient address"
    )

    # Reader context for every explainer
    organization_profile: Optional[str] = Field(
        default=None,
        max_length=ORGANIZATION_PROFILE_MAX_CHARS,
        description=(
            "Short description of the organization, its business, main workloads, and design "
            "principles. The writer uses it to explain what an update means here. The Admin "
            "console can override it when admin_configuration_source is managed."
        ),
    )

    # Subscribers (subscriber list — JSON array string)
    subscribers: Optional[str] = Field(
        default=None,
        description='Subscriber list JSON (e.g., [{"email":"a@co.com","name":"Alice","role":"Infra Management","language":"ko"}])',
    )

    # Application Settings
    log_level: str = Field(
        default="INFO", description="Logging level (DEBUG|INFO|WARNING|ERROR|CRITICAL)"
    )
    log_file_enabled: bool = Field(default=True, description="Enable file logging")
    log_file_dir: str = Field(default="logs", description="Log file directory")
    log_console_level: Optional[str] = Field(
        default=None,
        description="Console log level override (default: same as LOG_LEVEL)",
    )

    # OpenTelemetry tracing and redacted error logs (optional)
    otel_enabled: bool = Field(
        default=False,
        description=(
            "Enable OpenTelemetry tracing and redacted application warning/error logs. "
            "Requires azure-monitor-opentelemetry and APPLICATIONINSIGHTS_CONNECTION_STRING. "
            "OTEL_SDK_DISABLED=true disables export for offline tests."
        ),
    )
    applicationinsights_connection_string: Optional[str] = Field(
        default=None,
        description="Workspace-based Application Insights connection string for traces and errors",
    )

    report_language: str = Field(
        default=DEFAULT_LANGUAGE,
        description=(
            "Default report language. Must be one of the codes registered in src/i18n. "
            "Subscribers can override with their own language setting."
        ),
    )

    @field_validator("report_language")
    @classmethod
    def validate_report_language(cls, v: str) -> str:
        """Normalize and restrict report_language to registered languages.

        Unlike a subscriber's language, the tenant-wide default is a system
        boundary — a typo here would mislocalize every report, so an
        unregistered code fails fast instead of degrading.
        """
        code = normalize_language(v)
        if not is_supported(code):
            supported = ", ".join(supported_language_codes())
            raise ValueError(f"report_language must be one of [{supported}], got '{v}'")
        return code

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Restrict log_level to valid Python logging levels."""
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        v_upper = v.upper()
        if v_upper not in allowed:
            raise ValueError(f"log_level must be one of {allowed}, got '{v}'")
        return v_upper

    # API Security
    api_key: Optional[str] = Field(
        default=None,
        description="Key expected by /api/analyze. The endpoint is disabled without one.",
    )

    # Batch Analysis Concurrency
    max_concurrent_analyses: int = Field(
        default=3,
        ge=1,
        description="Maximum number of updates to analyze concurrently in batch mode (1=sequential)",
    )

    # Wall-clock run budget
    run_time_budget_s: int = Field(
        default=39600,
        description=(
            "Wall-clock budget in seconds for one end-to-end run. The WebJob has no hard "
            "wall-clock limit, but plan maintenance restarts the site, so the default (39600s = 11h) "
            "leaves time to defer unfinished updates and commit the checkpoint. Set to 0 to disable."
        ),
    )

    # ── Microsoft Foundry Prompt Agents ───────────────────────
    # The analysis runs in this process; only model calls go to Foundry. The agents, their
    # instructions, and tools are part of the application, which publishes them itself.
    foundry_project_endpoint: Optional[str] = Field(
        default=None,
        description=(
            "Microsoft Foundry project endpoint, e.g. "
            "https://<resource>.services.ai.azure.com/api/projects/<project>"
        ),
    )
    foundry_model_deployment: str = Field(
        default="gpt-6-luna",
        description="Name of the model deployment the published agents use.",
    )
    foundry_writing_model_deployment: str = Field(
        default="",
        description=(
            "Another model deployment for the agents that write the text of a report, the writer "
            "and the editor. A larger model phrases better; the research does not need it. Empty "
            "uses foundry_model_deployment for all agents."
        ),
    )
    foundry_agent_timeout_s: int = Field(
        default=300,
        ge=30,
        description="Timeout of one Prompt Agent request in seconds.",
    )

    @field_validator("foundry_model_deployment", mode="before")
    @classmethod
    def default_blank_model_deployment(cls, value: Optional[str]) -> str:
        """Treat an empty application setting as unset."""
        return str(value or "").strip() or "gpt-6-luna"

    # ── Scheduling & durable state ──────────────────────────────
    # A triggered WebJob runs the scheduled digest and the App Service web app serves
    # Admin/Archive and manual runs. Both execute the same analysis pipeline.
    schedule_cron_expression: str = Field(
        default="0 2 * * *",
        description=(
            "Deployment-owned UTC cron retained as the protected default schedule. "
            "The WebJob itself runs a short dispatcher cadence."
        ),
    )
    checkpoint_blob_url: Optional[str] = Field(
        default=None,
        description=(
            "HTTPS URL of the blob holding the digest checkpoint, e.g. https://"
            "<account>.blob.core.windows.net/azbrief-state/checkpoint.json. Read "
            "and written with the workload's managed identity."
        ),
    )
    checkpoint_file_path: Optional[str] = Field(
        default=None,
        description=(
            "Local file holding the digest checkpoint. Development fallback used "
            "only when checkpoint_blob_url is unset."
        ),
    )
    admin_config_blob_url: Optional[str] = Field(
        default=None,
        description=(
            "HTTPS URL of the JSON blob holding Admin-managed subscribers and "
            "administrator principals. Read and written with the control-plane identity."
        ),
    )
    archive_blob_container_url: Optional[str] = Field(
        default=None,
        description=(
            "HTTPS URL of the private container holding immutable canonical analysis "
            "documents. Read and written with the control-plane managed identity."
        ),
    )
    archive_file_path: Optional[str] = Field(
        default=None,
        description=(
            "Local directory holding immutable analysis documents. Development fallback "
            "used only when archive_blob_container_url is unset."
        ),
    )
    archive_base_url: Optional[str] = Field(
        default=None,
        description="Public or VNet-local HTTPS base URL used for authenticated archive links.",
    )

    # ── Admin page (enterprise profile) ─────────────────────────
    admin_ui_enabled: bool = Field(
        default=False,
        description=(
            "Serve the /admin page and /api/admin endpoints. Off by default — the "
            "ARM template only turns it on once Entra sign-in and an explicit "
            "principal allow-list are both configured."
        ),
    )
    admin_require_auth: bool = Field(
        default=True,
        description=(
            "Require an authenticated principal (App Service Entra ID sign-in) "
            "for every admin route. Disable only for local development."
        ),
    )
    admin_allowed_principals: Optional[str] = Field(
        default=None,
        description=(
            "Comma-separated allow-list of admin principals (UPN/email or object "
            "ID). An empty list denies everyone, so the page fails closed."
        ),
    )
    auth_provider: Literal["entra", "password"] = Field(
        default="entra",
        description=(
            "Browser authentication provider for /admin and /archive: 'entra' uses App Service "
            "Easy Auth (Microsoft Entra ID); 'password' uses built-in ID/Password session sign-in."
        ),
    )
    admin_username: str = Field(
        default="admin",
        description="Administrator sign-in username when auth_provider is 'password'.",
    )
    admin_password: Optional[str] = Field(
        default=None,
        description=(
            "Optional administrator password resolved from Key Vault (@Microsoft.KeyVault(...)) "
            "when auth_provider is 'password'."
        ),
    )
    admin_password_hash: Optional[str] = Field(
        default=None,
        description=(
            "Salted OWASP scrypt verifier (scrypt:N:r:p:salt:digest) used when auth_provider "
            "is 'password' and admin_password is unset."
        ),
    )
    auth_session_hours: int = Field(
        default=8,
        ge=1,
        le=24,
        description="Maximum lifetime in hours for one built-in password session.",
    )

    @field_validator("auth_provider", mode="before")
    @classmethod
    def normalize_auth_provider(cls, value) -> str:
        if value is None or str(value).strip() == "":
            return "entra"
        normalized = str(value).strip().lower()
        if normalized not in {"entra", "password"}:
            raise ValueError("auth_provider must be 'entra' or 'password'")
        return normalized

    admin_configuration_source: Literal["managed", "environment"] = Field(
        default="managed",
        description=(
            "managed keeps subscribers, administrators, and extra UTC schedules editable in the "
            "Admin console (durable blob). environment makes application settings the only source: "
            "the console becomes read-only and only automatic-run lease state is persisted."
        ),
    )
    automatic_run_times_utc: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description=(
            "JSON array of UTC HH:MM times added to the protected default schedule when "
            'admin_configuration_source is environment (e.g. \'["02:00", "14:30"]\').'
        ),
    )

    @field_validator("automatic_run_times_utc", mode="before")
    @classmethod
    def parse_automatic_run_times_utc(cls, value) -> list[str]:
        """Parse and validate daily UTC HH:MM schedule times."""
        if value is None or value == "":
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            try:
                parsed_raw = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "automatic run time must be a JSON array of HH:MM strings"
                ) from exc
        else:
            parsed_raw = value
        if not isinstance(parsed_raw, list):
            raise ValueError("automatic run time must be a JSON array of HH:MM strings")
        seen: set[str] = set()
        normalized: list[str] = []
        for item in parsed_raw:
            candidate = str(item).strip() if isinstance(item, str) else ""
            if not re.fullmatch(r"\d{2}:\d{2}", candidate):
                raise ValueError("automatic run time must use HH:MM in UTC")
            hours, minutes = (int(part) for part in candidate.split(":"))
            if not (0 <= hours <= 23 and 0 <= minutes <= 59):
                raise ValueError("automatic run time must use HH:MM in UTC")
            canonical = f"{hours:02d}:{minutes:02d}"
            if canonical not in seen:
                seen.add(canonical)
                normalized.append(canonical)
        return sorted(normalized)

    @model_validator(mode="after")
    def validate_environment_configuration(self) -> "Settings":
        """Fail closed at startup when environment-owned SUBSCRIBERS JSON is malformed."""
        if self.admin_configuration_source == "environment" and self.subscribers:
            stripped = self.subscribers.strip()
            if stripped:
                try:
                    raw = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError("environment-only SUBSCRIBERS must be valid JSON") from exc
                if not isinstance(raw, list):
                    raise ValueError("environment-only SUBSCRIBERS must be a JSON list")
                for item in raw:
                    if not isinstance(item, dict):
                        raise ValueError(
                            "environment-only SUBSCRIBERS entries must be JSON objects"
                        )
                    try:
                        Subscriber(**item)
                    except Exception as exc:
                        raise ValueError(
                            f"environment-only SUBSCRIBERS entry is invalid: {exc}"
                        ) from exc
        return self

    # ── Analysis archive (enterprise profile) ──────────────────
    archive_ui_enabled: bool = Field(
        default=False,
        description=(
            "Serve /archive and /api/archive endpoints. The ARM template enables this "
            "only when archive storage and Entra sign-in are configured."
        ),
    )
    archive_require_auth: bool = Field(
        default=True,
        description="Require an EasyAuth principal for archive routes. Local development only.",
    )
    archive_allowed_principals: Optional[str] = Field(
        default=None,
        description=(
            "Comma-separated archive-reader UPNs, object IDs, or group IDs. Admin "
            "principals are readers automatically; an empty combined list denies everyone."
        ),
    )

    @field_validator("archive_blob_container_url")
    @classmethod
    def validate_archive_blob_url(cls, value: Optional[str]) -> Optional[str]:
        """Restrict Storage bearer tokens to Azure Blob container endpoints."""
        if value is None or not value.strip():
            return None
        return normalize_archive_blob_container_url(value)

    @field_validator("archive_base_url")
    @classmethod
    def validate_archive_base_url(cls, value: Optional[str]) -> Optional[str]:
        """Keep browser deep links on a plain HTTPS origin."""
        if value is None or not value.strip():
            return None
        normalized = value.strip().rstrip("/")
        parsed = urlparse(normalized)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("archive URLs must be plain https URLs without query or fragment")
        return normalized

    @property
    def use_foundry(self) -> bool:
        """Return True when the Foundry project that hosts the agents is configured."""
        return bool((self.foundry_project_endpoint or "").strip())

    @property
    def target_subscriptions(self) -> list[str]:
        """Subscriptions to inspect; an empty list means every readable subscription."""
        configured = self.azbrief_subscription_ids or ""
        return [item.strip() for item in configured.split(",") if item.strip()]

    def get_admin_allowed_principals(self) -> set[str]:
        """Parse ADMIN_ALLOWED_PRINCIPALS into a lowercase set.

        An empty result means nobody is allowed — the admin surface fails
        closed rather than defaulting to open access.
        """
        if not self.admin_allowed_principals:
            return set()
        return {
            part.strip().lower()
            for part in self.admin_allowed_principals.split(",")
            if part.strip()
        }

    @property
    def archive_enabled(self) -> bool:
        """Return whether a durable archive backend is configured."""
        return bool(self.archive_blob_container_url or self.archive_file_path)

    def get_archive_allowed_principals(self) -> set[str]:
        """Return explicit archive readers plus every configured administrator."""
        readers = {
            part.strip().lower()
            for part in (self.archive_allowed_principals or "").split(",")
            if part.strip()
        }
        return readers | self.get_admin_allowed_principals()

    @property
    def effective_managed_identity_client_id(self) -> Optional[str]:
        """Return the configured User-Assigned Managed Identity client ID, if any."""
        candidate = (self.azure_client_id or self.azbrief_managed_identity_client_id or "").strip()
        return candidate or None

    @property
    def use_email(self) -> bool:
        """Check if email should be sent through Logic App relay or Microsoft Graph sendMail."""
        has_channel = bool(
            (self.email_sender_address or "").strip() or (self.mail_logic_app_url or "").strip()
        )
        return bool(
            self.mail_enabled
            and has_channel
            and ((self.email_recipient_address or "").strip() or self.get_subscribers())
        )

    def get_subscribers(self) -> list[Subscriber]:
        """Parse SUBSCRIBERS JSON string into a list of Subscriber objects.

        Deduplicates by email address (last entry wins). If duplicate emails
        are found, a warning is logged because one email address should have
        exactly one language/role configuration — duplicates cause redundant
        LLM customization calls and double email delivery.

        Returns:
            List of unique subscribers, or empty list if not configured
        """
        if not self.subscribers:
            return []
        try:
            raw = json.loads(self.subscribers)
            if not isinstance(raw, list):
                return []
            parsed = [Subscriber(**item) for item in raw]

            # Deduplicate by email (last wins)
            seen: dict[str, Subscriber] = {}
            for sub in parsed:
                if sub.email in seen:
                    import structlog

                    structlog.get_logger().warning(
                        "duplicate_subscriber_email",
                        email=sub.email,
                        kept_name=sub.name,
                        kept_language=sub.language,
                        replaced_name=seen[sub.email].name,
                        replaced_language=seen[sub.email].language,
                    )
                seen[sub.email] = sub
            return list(seen.values())
        except (json.JSONDecodeError, TypeError, ValueError):
            return []


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


def get_azure_credential():
    """Create Azure credential honoring User-Assigned Managed Identity rules.

    On Azure App Service (``WEBSITE_SITE_NAME`` set), System-Assigned Managed Identity
    is disabled by KT governance, so an explicit User-Assigned Managed Identity
    ``client_id`` is required and passed directly to ``ManagedIdentityCredential``.
    Outside App Service, ``DefaultAzureCredential`` is used for local development.

    Returns:
        Configured Azure TokenCredential instance.
    """
    settings = get_settings()
    client_id = settings.effective_managed_identity_client_id
    if _os.environ.get("WEBSITE_SITE_NAME"):
        if not client_id:
            raise RuntimeError(
                "AZURE_CLIENT_ID is required on Azure App Service because System-Assigned "
                "Managed Identity is disabled."
            )
        from azure.identity import ManagedIdentityCredential

        return ManagedIdentityCredential(client_id=client_id)

    from azure.identity import DefaultAzureCredential

    kwargs = {}
    if client_id:
        kwargs["managed_identity_client_id"] = client_id
    return DefaultAzureCredential(**kwargs)
