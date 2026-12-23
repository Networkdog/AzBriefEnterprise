"""Configuration management for AzBrief Enterprise."""

import json
import os as _os
import re
from functools import lru_cache
from typing import Annotated, Literal, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from src.agent.scope import AnalysisScope
from src.i18n import DEFAULT_LANGUAGE, is_supported, normalize_language, supported_language_codes
from src.services.blob_client import validate_blob_container_url

_SKIP_DOTENV = bool(_os.environ.get("AZBRIEF_SKIP_DOTENV"))
if not _SKIP_DOTENV:
    load_dotenv(override=not _os.environ.get("WEBSITE_SITE_NAME"))

SPECIALIST_AGENT_ROLES = (
    "coordinator",
    "resource_graph",
    "azure_api",
    "report_writer",
    "quality_reviewer",
)
EVIDENCE_SPECIALIST_ROLES = ("resource_graph", "azure_api")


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


class FoundryAgentSpec(BaseModel):
    """One Foundry Prompt Agent participating in specialist collaboration.

    Each entry names an agent that already exists in the Foundry project, so
    its tools, model and guardrails stay governed in Foundry rather than
    hard-coded here.

    Names and roles are resolved from explicit Settings fields.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    role: str

    @field_validator("role", mode="before")
    @classmethod
    def validate_role(cls, v: str) -> str:
        """Restrict the role to the explicit specialist team."""
        v_lower = v.strip().lower()
        if v_lower not in SPECIALIST_AGENT_ROLES:
            raise ValueError(f"role must be one of {SPECIALIST_AGENT_ROLES}, got '{v}'")
        return v_lower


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
    azure_subscription_id: Optional[str] = Field(
        default=None,
        description="Azure Subscription ID (optional - if not set, use all accessible subscriptions in tenant)",
    )
    azbrief_subscription_ids: Optional[str] = Field(
        default=None,
        description="Optional comma-separated target subscription IDs for KT App Service scope",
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

    # Custom Prompt
    custom_system_prompt: Optional[str] = Field(
        default=None,
        description="Additional system prompt (injected via CUSTOM_SYSTEM_PROMPT env var)",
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
        description="API key for authenticating /api/* endpoints. If not set, endpoints are open.",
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

    # Report delivery filtering
    report_filtering_enabled: bool = Field(
        default=False,
        description=(
            "When True, updates classified as not_relevant (should_notify=False) are suppressed "
            "from email notifications to reduce noise. When False (default), every analyzed update "
            "is delivered — no report is omitted by relevance filtering."
        ),
    )

    # G-Eval report quality judge (LLM-as-a-Judge)
    geval_enabled: bool = Field(
        default=True,
        description="Enable the G-Eval LLM-as-a-Judge quality evaluator in the report loop",
    )
    geval_target_score: float = Field(
        default=4.5,
        description=(
            "G-Eval passing threshold on the 1-5 scale (5 is an unreachable ideal, "
            "4 is production-excellent). The self-improvement loop stops at this score."
        ),
    )
    geval_logprob_normalization: bool = Field(
        default=True,
        description=(
            "Refine integer G-Eval scores into continuous values via token log-probabilities. "
            "Auto-disabled for o-series reasoning models that do not expose logprobs."
        ),
    )
    geval_max_iterations: int = Field(
        default=3,
        description="Maximum generate→evaluate→improve iterations in the quality loop",
    )
    geval_runtime_enabled: bool = Field(
        default=False,
        description=(
            "Run the quality-reviewer Prompt Agent inside analyze_update and let it drive "
            "one report-writer revision when the score misses geval_target_score. "
            "Off by default in production to avoid 5-11 extra LLM calls per update."
        ),
    )

    # Agent trajectory / tool-call accuracy evaluation (rule-based, process quality)
    trajectory_eval_enabled: bool = Field(
        default=True,
        description=(
            "Evaluate the agent's execution trajectory (tool-call accuracy, retry "
            "burden, KQL failure rate, revision churn) after each analysis. "
            "Rule-based and cheap — complements the G-Eval report-quality judge."
        ),
    )

    # ── Action-item safety verification (multi-layer gate) ──────
    # Action items are the only part of a report a reader may execute verbatim
    # against a production subscription, so they are gated separately from
    # report-quality evaluation.
    action_verification_enabled: bool = Field(
        default=True,
        description=(
            "Run the multi-layer safety gate over action items before delivery: "
            "static pattern checks (destructive commands, unresolved placeholders, "
            "ungrounded resource names, fabricated deadlines), an adversarial LLM "
            "cross-check, and a policy gate. Disabling it ships unverified items."
        ),
    )
    action_verification_cross_check: bool = Field(
        default=True,
        description=(
            "Layer 2: re-review every action item with an independent adversarial "
            "LLM pass over the same evidence. When disabled or unavailable, items "
            "are labelled 'unverified' rather than 'verified'."
        ),
    )
    action_verification_withhold_commands: bool = Field(
        default=True,
        description=(
            "Layer 3: strip the CLI command from an action item that failed "
            "verification so it can never be copy-pasted into a production shell. "
            "The task and the defect explanation are still delivered."
        ),
    )

    # ── Microsoft Foundry Agent Service runtime ──────────────
    # Every model-mediated operation goes through a named agent in this project.
    # Models, tools, guardrails, and memory are governed by the agent definition
    # in Foundry rather than by application-side endpoint or API-key settings.
    foundry_project_endpoint: Optional[str] = Field(
        default=None,
        description=(
            "Microsoft Foundry project endpoint, e.g. "
            "https://<resource>.services.ai.azure.com/api/projects/<project>"
        ),
    )
    foundry_hosted_agent_name: Optional[str] = Field(
        default=None,
        description=(
            "Foundry Hosted Agent that owns the complete Plan-Execute-Evaluate-Report "
            "workflow and subscriber customization. Required by the App Service web app and WebJob."
        ),
    )
    foundry_hosted_agent_version: Optional[str] = Field(
        default=None,
        description="Optional explicit Foundry Hosted Agent version (empty uses latest active version).",
    )
    foundry_hosted_agent_timeout_s: int = Field(
        default=1800,
        description="Wall-clock timeout for one complete Hosted Agent analysis request.",
    )
    foundry_coordinator_agent_name: Optional[str] = Field(
        default=None,
        description="Prompt Agent that coordinates evidence planning and task revision.",
    )
    foundry_resource_graph_agent_name: Optional[str] = Field(
        default=None,
        description=(
            "Prompt Agent specialized in Resource Graph KQL authoring and result analysis."
        ),
    )
    foundry_azure_api_agent_name: Optional[str] = Field(
        default=None,
        description="Prompt Agent specialized in ARM, Cost Management, and Billing evidence.",
    )
    foundry_report_writer_agent_name: Optional[str] = Field(
        default=None,
        description="Prompt Agent specialized in clear, evidence-grounded report writing.",
    )
    foundry_quality_reviewer_agent_name: Optional[str] = Field(
        default=None,
        description="Prompt Agent that judges report quality and supplies bounded corrections.",
    )
    foundry_model_deployment: Optional[str] = Field(
        default=None,
        description=(
            "Single-model override for Prompt Agent provisioning; existing same-model "
            "generation settings remain unmanaged."
        ),
    )
    foundry_core_model_deployment: Optional[str] = Field(
        default=None,
        description="Core Prompt Agent deployment (default: gpt-6-luna). Provisioning only.",
    )
    foundry_core_reasoning_effort: Literal["low", "medium", "high"] = Field(
        default="medium",
        description="Required reasoning effort for the core provisioning tier.",
    )
    foundry_coordinator_learn_transport: Literal["managed_mcp", "hosted"] = Field(
        default="managed_mcp",
        description=(
            "Coordinator documentation transport selected at Prompt Agent provisioning. "
            "hosted uses the existing allow-listed Microsoft Learn tools inside the Hosted "
            "Agent instead of Foundry's managed MCP discovery proxy."
        ),
    )
    foundry_coordinator_web_search_enabled: bool = Field(
        default=False,
        description=(
            "Provision Web Search on the coordinator Prompt Agent. Microsoft Learn remains "
            "the primary source and Web Search may only supplement missing or current facts."
        ),
    )
    foundry_agent_timeout_s: int = Field(
        default=180,
        description="Per-Prompt-Agent timeout inside the analysis runtime, in seconds.",
    )

    @field_validator(
        "foundry_coordinator_agent_name",
        "foundry_resource_graph_agent_name",
        "foundry_azure_api_agent_name",
        "foundry_report_writer_agent_name",
        "foundry_quality_reviewer_agent_name",
        mode="before",
    )
    @classmethod
    def normalize_specialist_agent_name(cls, value):
        """Trim specialist names and treat blank values as unconfigured."""
        if value is None:
            return None
        normalized = str(value).strip()
        return normalized or None

    def foundry_agent_for_role(self, role: str = "coordinator") -> Optional[str]:
        """Resolve one explicit specialist role to its Prompt Agent name.

        Args:
            role: One of ``SPECIALIST_AGENT_ROLES``.

        Returns:
            Configured specialist Agent name.
        """
        if role not in SPECIALIST_AGENT_ROLES:
            raise ValueError(
                f"Unknown specialist role '{role}'. Expected one of {SPECIALIST_AGENT_ROLES}."
            )
        return getattr(self, f"foundry_{role}_agent_name")

    # ── Scheduling & durable state ──────────────────────────────
    # A triggered WebJob runs the scheduled digest and the App Service web app
    # serves API/Admin/MCP. Both delegate analysis to the Hosted Agent.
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

    @field_validator("geval_target_score")
    @classmethod
    def validate_geval_target_score(cls, v: float) -> float:
        """Keep the G-Eval target within the meaningful 1.0-5.0 band."""
        if not 1.0 <= v <= 5.0:
            raise ValueError(f"geval_target_score must be between 1.0 and 5.0, got {v}")
        return v

    @property
    def use_foundry(self) -> bool:
        """Return True when the endpoint and complete specialist roster are configured."""
        return bool(self.foundry_project_endpoint and self.has_complete_specialist_roster)

    @property
    def use_hosted_agent(self) -> bool:
        """Return True when the external Hosted Agent runtime is configured."""
        return bool(self.foundry_project_endpoint and self.foundry_hosted_agent_name)

    def get_foundry_specialist_agents(self) -> list[FoundryAgentSpec]:
        """Return configured specialists in canonical execution order."""
        configured_names = {
            "coordinator": self.foundry_coordinator_agent_name,
            "resource_graph": self.foundry_resource_graph_agent_name,
            "azure_api": self.foundry_azure_api_agent_name,
            "report_writer": self.foundry_report_writer_agent_name,
            "quality_reviewer": self.foundry_quality_reviewer_agent_name,
        }
        return [
            FoundryAgentSpec(name=configured_names[role], role=role)
            for role in SPECIALIST_AGENT_ROLES
            if configured_names[role]
        ]

    @property
    def has_complete_specialist_roster(self) -> bool:
        """Return whether all explicit specialist fields hold distinct Agent names."""
        names = [
            self.foundry_coordinator_agent_name,
            self.foundry_resource_graph_agent_name,
            self.foundry_azure_api_agent_name,
            self.foundry_report_writer_agent_name,
            self.foundry_quality_reviewer_agent_name,
        ]
        return bool(
            all(names)
            and len({name.casefold() for name in names if name}) == len(SPECIALIST_AGENT_ROLES)
        )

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
        candidate = (
            self.azure_client_id or self.azbrief_managed_identity_client_id or ""
        ).strip()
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
    Outside App Service, ``DefaultAzureCredential`` is used for local/Hosted runtimes.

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
