"""Live, on-demand connectivity diagnostics for the Admin console.

``src.admin.readiness`` only proves that settings are *present*. A deployment can
pass every configuration check while a Manual Run still fails because the
managed identity lacks a role, a private endpoint or DNS zone is missing, a Key
Vault reference never resolved, or the Hosted Agent container cannot start.

This module performs the same network calls a run depends on, with the web
app's own identity and network path, and classifies each failure into an
actionable hint:

* **Identity** - token acquisition for every audience the run needs.
* **Foundry** - Hosted Agent definition and version status, plus one Responses
  round trip with an intentionally invalid contract payload. The runtime
  answers ``trace_id="invalid-request"`` without calling any model, which
  proves network, authentication, RBAC, container start, and runtime
  construction end to end.
* **Storage** - checkpoint / Admin configuration blob reads, Archive container
  listing, and one write of the fixed ``state/diagnostics-probe.json`` blob.
* **Key Vault** - GET access to each referenced secret, including already
  resolved settings. Successful response bodies are not consumed.
* **Mail** - Logic App trigger validation and an independently opted-in test
  submission, or the Graph ``Mail.Send`` application role in the identity token.
* **Network** - outbound access to the Azure Update RSS feed.

Results never contain tokens, SAS signatures, secret values, or full callback
URLs; HTTP exception text is never echoed because it can embed the request URL.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Iterable, Literal, Mapping, Optional
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, Field, ValidationError
from structlog import get_logger

from src.agent.hosted_client import extract_response_text, hosted_agent_responses_endpoint
from src.agent.hosted_contract import HostedAgentResponse
from src.config import Settings, get_settings
from src.email.transport import post_logic_app_request
from src.rss.parser import AZURE_UPDATE_RSS_URL, AzureUpdateParser
from src.services.admin_config import resolve_admin_config_location
from src.services.blob_client import (
    BLOB_API_VERSION,
    STORAGE_SCOPE,
    container_url_for_blob,
    validate_blob_container_url,
    validate_blob_object_url,
)
from src.ui.auth import is_unresolved_keyvault_reference

logger = get_logger()

DiagnosticStatus = Literal["ok", "warning", "failed", "skipped"]

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
KEY_VAULT_SCOPE = "https://vault.azure.net/.default"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
ARM_SCOPE = "https://management.azure.com/.default"
ARM_ENDPOINT = "https://management.azure.com"
KEY_VAULT_API_VERSION = "7.4"
APP_SERVICE_API_VERSION = "2022-03-01"
PROBE_BLOB_NAME = "state/diagnostics-probe.json"
PROBE_CALLER_APP = "azbrief-diagnostics"
INVALID_REQUEST_TRACE_ID = "invalid-request"

DEFAULT_PROBE_TIMEOUT_S = 20.0
DEFAULT_ROUNDTRIP_TIMEOUT_S = 150.0

_STATUS_RANK = {"failed": 3, "warning": 2, "ok": 1, "skipped": 0}
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
_QUERY_LIKE = re.compile(r"\?\S*")
_URL_LIKE = re.compile(r"https?://\S+")
_KV_URL = re.compile(
    r"https://([a-z][a-z0-9-]{1,22}[a-z0-9]\.vault\.azure\.net)/secrets/"
    r"([a-z0-9-]{1,127})(?:/([a-z0-9-]{1,64}))?/?",
    re.IGNORECASE | re.ASCII,
)
_DNS_MARKERS = (
    "name or service not known",
    "nodename nor servname",
    "getaddrinfo",
    "no address associated",
    "temporary failure in name resolution",
    "name resolution",
)
_KNOWN_SECRET_SETTINGS = {
    "API_KEY": "api_key",
    "MAIL_LOGIC_APP_URL": "mail_logic_app_url",
    "ADMIN_PASSWORD": "admin_password",
}

GROUP_TITLES = {
    "identity": "Managed identity",
    "foundry": "Microsoft Foundry",
    "storage": "Storage Account",
    "key_vault": "Key Vault access",
    "mail": "Mail delivery",
    "network": "Outbound network",
}

HINT_FOUNDRY_RBAC = (
    "Grant 'Foundry User' (formerly 'Azure AI User') on the Foundry account (or project) "
    "to the web app's "
    "user-assigned managed identity, then retry after role propagation (up to 10 min)."
)
HINT_STORAGE_RBAC = (
    "Grant 'Storage Blob Data Contributor' on the 'azbrief' container "
    "to the web app's user-assigned managed identity."
)
HINT_STORAGE_NETWORK = (
    "Verify the storage firewall allows the VNet integration subnet or "
    "use the blob private endpoint with the privatelink.blob.core.windows.net DNS zone "
    "linked to the VNet, and keep vnetRouteAllEnabled=true."
)
HINT_PRIVATE_DNS = (
    "The host name did not resolve or the connection was refused. Check VNet "
    "integration, the private endpoint, and that the privatelink DNS zone is linked "
    "to the integrated VNet (or that customDnsServers forward to Azure DNS)."
)
HINT_KV_RBAC = (
    "Grant 'Key Vault Secrets User' on the vault to the identity configured as the "
    "web app's keyVaultReferenceIdentity."
)
HINT_KV_NETWORK = (
    "The vault firewall rejected this app. Allow the VNet integration subnet or use "
    "the vault private endpoint with privatelink.vaultcore.azure.net linked to the VNet."
)
HINT_KV_REFRESH = (
    "App Service caches reference values. Restart the web app or POST "
    "<site resource id>/config/configreferences/appsettings/refresh?api-version=2022-03-01 "
    "to resolve the reference again."
)


class DiagnosticResult(BaseModel):
    """One live probe outcome, safe to return to the browser."""

    id: str
    group: str
    name: str
    status: DiagnosticStatus
    target: str = ""
    message: str = ""
    hint: str = ""
    status_code: Optional[int] = None
    error_code: str = ""
    request_id: str = ""
    latency_ms: Optional[int] = None


class DiagnosticGroup(BaseModel):
    """Probes that share one dependency."""

    id: str
    title: str
    status: DiagnosticStatus
    results: list[DiagnosticResult] = Field(default_factory=list)


class DiagnosticsReport(BaseModel):
    """Complete live diagnostics returned to the Admin console."""

    ok: bool
    checked_at: datetime
    duration_ms: int
    counts: dict[str, int] = Field(default_factory=dict)
    groups: list[DiagnosticGroup] = Field(default_factory=list)


def safe_code(value: Any) -> str:
    """Return a machine-readable service code only when it is plainly safe."""
    return value if isinstance(value, str) and _SAFE_CODE.match(value) else ""


def safe_id(value: Any) -> str:
    """Return a correlation identifier only when it is plainly safe."""
    return value if isinstance(value, str) and _SAFE_ID.match(value) else ""


def safe_text(value: Any, limit: int = 240) -> str:
    """Collapse free text, strip URLs and query strings, and bound its length."""
    text = " ".join(str(value or "").split())
    text = _URL_LIKE.sub("<url>", text)
    text = _QUERY_LIKE.sub("", text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def worst_status(statuses: Iterable[str]) -> DiagnosticStatus:
    """Return the most severe status, or ``skipped`` when nothing ran."""
    worst: DiagnosticStatus = "skipped"
    for status in statuses:
        if _STATUS_RANK.get(status, 0) > _STATUS_RANK[worst]:
            worst = status  # type: ignore[assignment]
    return worst


def json_error_code(response: httpx.Response) -> str:
    """Return the innermost safe ``error.code`` from a JSON error body."""
    try:
        payload = response.json()
    except ValueError:
        return ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return ""
    inner = error.get("innererror") or error.get("innerError")
    if isinstance(inner, dict) and safe_code(inner.get("code")):
        return safe_code(inner.get("code"))
    return safe_code(error.get("code"))


def blob_error_code(response: httpx.Response) -> str:
    """Return the Storage ``x-ms-error-code`` (present even on HEAD responses)."""
    code = safe_code(response.headers.get("x-ms-error-code", ""))
    if code:
        return code
    match = re.search(r"<Code>([A-Za-z0-9]+)</Code>", response.text or "")
    return match.group(1) if match else ""


def url_host(raw: Optional[str]) -> str:
    """Return a display-safe host even when a dependency has malformed settings."""
    if not raw:
        return ""
    if is_unresolved_keyvault_reference(raw):
        return "Key Vault reference (unresolved)"
    try:
        return urlsplit(raw.strip()).hostname or "Invalid URL"
    except ValueError:
        return "Invalid URL"


def valid_relay_url(raw: str) -> bool:
    """Require an HTTPS relay without embedded credentials or a fragment."""
    try:
        parts = urlsplit(raw)
        return bool(
            parts.scheme == "https"
            and parts.hostname
            and parts.username is None
            and not parts.fragment
            and parts.port in (None, 443)
        )
    except ValueError:
        return False


def _vault_secret_url(raw: str) -> str:
    """Validate the data-plane destination before sending a Key Vault token."""
    raw = raw.strip()
    if not is_unresolved_keyvault_reference(raw) or not raw.endswith(")"):
        return ""
    fields: dict[str, str] = {}
    for part in raw.split("(", 1)[1][:-1].strip().rstrip(";").split(";"):
        key, _, value = part.partition("=")
        key = key.strip().casefold()
        if not value.strip() or key in fields:
            return ""
        fields[key] = value.strip()
    if fields.keys() == {"secreturi"}:
        url = fields["secreturi"]
    elif fields.keys() in (
        {"vaultname", "secretname"},
        {"vaultname", "secretname", "secretversion"},
    ):
        url = f"https://{fields['vaultname']}.vault.azure.net/secrets/{fields['secretname']}"
        if "secretversion" in fields:
            url += f"/{fields['secretversion']}"
    else:
        return ""
    match = _KV_URL.fullmatch(url)
    if not match:
        return ""
    host, name, pinned = match.groups()
    return f"https://{host.lower()}/secrets/{name}" + (f"/{pinned}" if pinned else "")


def parse_keyvault_reference(raw: str) -> tuple[str, str]:
    """Return only the validated vault host and secret name for display."""
    url = _vault_secret_url(raw)
    if not url:
        return "", ""
    parts = urlsplit(url)
    return parts.hostname or "", parts.path.split("/")[2]


def deployment_vault_references(settings: Settings) -> dict[str, str]:
    """Read the non-secret binding map retained after App Service resolution."""
    bindings = json.loads(settings.azbrief_key_vault_references or "{}")
    if not isinstance(bindings, dict) or any(
        not _SAFE_CODE.fullmatch(key) or not isinstance(value, str)
        for key, value in bindings.items()
    ):
        raise ValueError("Invalid Key Vault reference map")
    return {name: raw for name, raw in bindings.items() if raw}


def has_test_recipient(settings: Settings) -> bool:
    """Allow just one deployment-defined mailbox, never a list or user input."""
    recipient = (settings.email_recipient_address or "").strip()
    local, _, domain = recipient.partition("@")
    return bool(
        len(recipient) <= 254
        and len(local) <= 64
        and re.fullmatch(r"[\w+%'-]+(?:\.[\w+%'-]+)*", local, re.ASCII)
        and "." in domain
        and all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label, re.ASCII)
            for label in domain.lower().split(".")
        )
    )


def token_roles(token: str) -> list[str]:
    """Decode the unverified JWT payload and return its ``roles`` claim."""
    try:
        payload_segment = token.split(".")[1]
        decoded = base64.urlsafe_b64decode(payload_segment + "=" * (-len(payload_segment) % 4))
        roles = json.loads(decoded).get("roles", [])
    except Exception:
        return []
    return [role for role in roles if isinstance(role, str)] if isinstance(roles, list) else []


def classify_request_error(exc: BaseException) -> tuple[str, str]:
    """Map a transport exception to a safe message and hint without echoing its text."""
    name = type(exc).__name__
    lowered = str(exc).casefold()
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError)):
        return (
            f"No response before the timeout ({name})",
            "A private endpoint, firewall, or route-all egress rule may be dropping packets.",
        )
    if isinstance(exc, httpx.ConnectError) and any(m in lowered for m in _DNS_MARKERS):
        return f"DNS resolution failed ({name})", HINT_PRIVATE_DNS
    if isinstance(exc, httpx.ConnectError):
        return f"Connection failed ({name})", HINT_PRIVATE_DNS
    return f"Request failed ({name})", "Check the web app log stream for this probe's request."


def _result(
    probe_id: str,
    group: str,
    name: str,
    status: DiagnosticStatus,
    message: str,
    *,
    target: str = "",
    hint: str = "",
    response: Optional[httpx.Response] = None,
    error_code: str = "",
    request_id: str = "",
    started: Optional[float] = None,
) -> DiagnosticResult:
    return DiagnosticResult(
        id=probe_id,
        group=group,
        name=name,
        status=status,
        target=target,
        message=message,
        hint="" if status == "ok" else hint,
        status_code=response.status_code if response is not None else None,
        error_code=error_code,
        request_id=request_id,
        latency_ms=int((time.monotonic() - started) * 1000) if started is not None else None,
    )


def _request_id(response: httpx.Response) -> str:
    for header in ("apim-request-id", "x-ms-request-id", "x-ms-client-request-id"):
        value = safe_id(response.headers.get(header, ""))
        if value:
            return value
    return ""


class AdminDiagnostics:
    """Run live dependency probes with the web app's identity and network path."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        credential_factory: Optional[Callable[[], Any]] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        environ: Optional[Mapping[str, str]] = None,
        probe_timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
        roundtrip_timeout_s: float = DEFAULT_ROUNDTRIP_TIMEOUT_S,
        send_test_email: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self._credential_factory = credential_factory
        self._transport = transport
        self._environ = environ if environ is not None else os.environ
        self._probe_timeout_s = probe_timeout_s
        self._roundtrip_timeout_s = roundtrip_timeout_s
        self._send_test_email = send_test_email
        try:
            self._bindings: Optional[dict[str, str]] = deployment_vault_references(self.settings)
        except ValueError:
            self._bindings = None
        self._tokens: dict[str, str] = {}
        self._token_errors: dict[str, str] = {}

    # ------------------------------------------------------------------ setup

    def _unresolved_references(self) -> list[tuple[str, str]]:
        """Return ``(setting_name, raw_reference)`` for literal Key Vault references."""
        found: dict[str, str] = {}
        for name, value in self._environ.items():
            if is_unresolved_keyvault_reference(value):
                found[name] = value
        for setting_name, field_name in _KNOWN_SECRET_SETTINGS.items():
            value = getattr(self.settings, field_name, None)
            if is_unresolved_keyvault_reference(value) and setting_name not in found:
                found[setting_name] = str(value)
        return sorted(found.items())

    def _app_service_site(self) -> Optional[tuple[str, str, str]]:
        """Return ``(subscription, resource_group, site)`` when running on App Service."""
        site = (self._environ.get("WEBSITE_SITE_NAME") or "").strip()
        group = (self._environ.get("WEBSITE_RESOURCE_GROUP") or "").strip()
        owner = (self._environ.get("WEBSITE_OWNER_NAME") or "").strip()
        subscription = owner.split("+", 1)[0] if "+" in owner else ""
        if site and group and re.fullmatch(r"[0-9a-fA-F-]{36}", subscription):
            return subscription, group, site
        return None

    def _admin_config_blob_url(self) -> str:
        """Return the Blob URL the Admin configuration store actually uses, if Blob-backed.

        ``ADMIN_CONFIG_BLOB_URL`` is usually empty, in which case the store derives a sibling
        of the checkpoint blob; probing only the explicit setting would miss that document.
        """
        try:
            kind, location = resolve_admin_config_location(self.settings)
        except ValueError:
            if self.settings.admin_configuration_source == "environment":
                return ""
            return (self.settings.admin_config_blob_url or "").strip()
        return location if kind == "blob" else ""

    def _mail_mode(self) -> str:
        if not self.settings.mail_enabled:
            return "disabled"
        if (self.settings.mail_logic_app_url or "").strip():
            return "logic_app"
        if (self.settings.email_sender_address or "").strip():
            return "graph"
        return "unconfigured"

    def _required_scopes(self, references: list[tuple[str, str]]) -> dict[str, tuple[str, str]]:
        settings = self.settings
        scopes: dict[str, tuple[str, str]] = {}
        if settings.foundry_project_endpoint:
            scopes["foundry"] = ("Microsoft Foundry", FOUNDRY_SCOPE)
        if (
            settings.checkpoint_blob_url
            or self._admin_config_blob_url()
            or settings.archive_blob_container_url
        ):
            scopes["storage"] = ("Azure Storage", STORAGE_SCOPE)
        discover = bool(self._app_service_site() and not settings.azbrief_key_vault_references)
        if references or self._bindings or discover:
            scopes["key_vault"] = ("Azure Key Vault", KEY_VAULT_SCOPE)
            if discover or (references and self._app_service_site()):
                scopes["arm"] = ("Azure Resource Manager", ARM_SCOPE)
        mode = self._mail_mode()
        audience = (settings.mail_logic_app_audience or "").strip().rstrip("/")
        if mode == "graph":
            scopes["graph"] = ("Microsoft Graph", GRAPH_SCOPE)
        elif mode == "logic_app" and audience:
            scopes["logic_app"] = ("Logic App audience", f"{audience}/.default")
        return scopes

    def _identity_label(self) -> str:
        client_id = self.settings.effective_managed_identity_client_id
        return f"UAMI {client_id}" if client_id else "DefaultAzureCredential"

    async def _acquire_tokens(
        self, scopes: dict[str, tuple[str, str]]
    ) -> list[DiagnosticResult]:
        target = self._identity_label()
        if not scopes:
            return [
                _result(
                    "identity_tokens",
                    "identity",
                    "Token acquisition",
                    "skipped",
                    "No Azure dependency is configured.",
                    target=target,
                )
            ]
        try:
            if self._credential_factory is not None:
                credential = self._credential_factory()
            else:
                from src.config import get_azure_credential

                credential = get_azure_credential()
        except Exception as exc:
            message = f"Credential could not be created ({type(exc).__name__})"
            for key in scopes:
                self._token_errors[key] = message
            return [
                _result(
                    "identity_credential",
                    "identity",
                    "Managed identity credential",
                    "failed",
                    message,
                    target=target,
                    hint=(
                        "Set AZURE_CLIENT_ID to the client ID of the user-assigned identity "
                        "attached to this web app (Identity > User assigned)."
                    ),
                )
            ]

        async def acquire(key: str, label: str, scope: str) -> DiagnosticResult:
            started = time.monotonic()
            audience = label if key == "logic_app" else scope
            try:
                token = await asyncio.wait_for(
                    asyncio.to_thread(credential.get_token, scope), self._probe_timeout_s
                )
            except Exception as exc:
                message = f"Token request failed ({type(exc).__name__})"
                self._token_errors[key] = message
                return _result(
                    f"identity_{key}",
                    "identity",
                    f"Token: {label}",
                    "warning" if key == "arm" else "failed",
                    message,
                    target=f"{target} · {audience}",
                    hint=(
                        "Verify AZURE_CLIENT_ID matches a user-assigned identity attached to "
                        "this web app and that AZURE_TENANT_ID is the identity's tenant."
                    ),
                    started=started,
                )
            self._tokens[key] = str(token.token)
            expires_on = getattr(token, "expires_on", 0) or 0
            remaining = int((expires_on - time.time()) / 60) if expires_on else 0
            return _result(
                f"identity_{key}",
                "identity",
                f"Token: {label}",
                "ok",
                f"Token acquired (valid for {remaining} min)" if remaining > 0 else "Token acquired",
                target=f"{target} · {audience}",
                started=started,
            )

        try:
            return list(
                await asyncio.gather(
                    *(acquire(key, label, scope) for key, (label, scope) in scopes.items())
                )
            )
        finally:
            close = getattr(credential, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    def _token_or_skip(
        self, key: str, probe_id: str, group: str, name: str, target: str
    ) -> tuple[Optional[str], Optional[DiagnosticResult]]:
        token = self._tokens.get(key)
        if token:
            return token, None
        return None, _result(
            probe_id,
            group,
            name,
            "skipped",
            "Skipped because the token request failed (see Managed identity).",
            target=target,
        )

    # ---------------------------------------------------------------- foundry

    async def _probe_foundry(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        settings = self.settings
        endpoint = (settings.foundry_project_endpoint or "").rstrip("/")
        name = settings.foundry_hosted_agent_name or ""
        if not endpoint or not name:
            return [
                _result(
                    "foundry_agent",
                    "foundry",
                    "Hosted Agent definition",
                    "failed",
                    "FOUNDRY_PROJECT_ENDPOINT or FOUNDRY_HOSTED_AGENT_NAME is not set.",
                    hint="Set both settings; Manual Run has no local analysis fallback.",
                )
            ]
        host = urlsplit(endpoint).hostname or ""
        target = f"{host} · agent {name}"
        token, skipped = self._token_or_skip(
            "foundry", "foundry_agent", "foundry", "Hosted Agent definition", target
        )
        if skipped:
            return [skipped]
        headers = {"Authorization": f"Bearer {token}"}
        agent_url = f"{endpoint}/agents/{quote(name, safe='')}"
        results: list[DiagnosticResult] = []

        started = time.monotonic()
        response = await client.get(agent_url, params={"api-version": "v1"}, headers=headers)
        latest: dict[str, Any] = {}
        if response.status_code == 200:
            payload = response.json() if response.content else {}
            if not isinstance(payload, dict):
                payload = {}
            versions = payload.get("versions")
            if isinstance(versions, dict) and isinstance(versions.get("latest"), dict):
                latest = versions["latest"]
            definition = latest.get("definition") or payload.get("definition") or {}
            kind = definition.get("kind", "") if isinstance(definition, dict) else ""
            latest_version = str(latest.get("version") or "")
            message = _join_message(
                "Agent found",
                f"kind {kind}" if kind else "",
                f"latest version {latest_version}" if latest_version else "",
            )
            if kind != "hosted":
                results.append(
                    _result(
                        "foundry_agent",
                        "foundry",
                        "Hosted Agent definition",
                        "failed",
                        (
                            f"{message}; expected kind 'hosted'."
                            if kind
                            else "The response did not identify a Hosted Agent."
                        ),
                        target=target,
                        hint="Verify FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_HOSTED_AGENT_NAME.",
                        response=response,
                        request_id=_request_id(response),
                        started=started,
                    )
                )
            else:
                results.append(
                    _result(
                        "foundry_agent",
                        "foundry",
                        "Hosted Agent definition",
                        "ok",
                        message,
                        target=target,
                        response=response,
                        request_id=_request_id(response),
                        started=started,
                    )
                )
        else:
            results.append(self._foundry_http_failure(
                "foundry_agent", "Hosted Agent definition", target, response, started, name
            ))
            results.append(
                _result(
                    "foundry_version",
                    "foundry",
                    "Hosted Agent version",
                    "skipped",
                    "Skipped because the agent definition could not be read.",
                    target=target,
                )
            )
            results.extend(await self._probe_specialists(client, endpoint, headers))
            return results

        results.append(await self._probe_version(client, agent_url, headers, target, latest))
        results.extend(await self._probe_specialists(client, endpoint, headers))
        return results

    def _foundry_http_failure(
        self,
        probe_id: str,
        name: str,
        target: str,
        response: httpx.Response,
        started: float,
        agent_name: str,
    ) -> DiagnosticResult:
        code = json_error_code(response)
        status = response.status_code
        if status == 401:
            hint = (
                "The token was rejected. Check AZURE_TENANT_ID and that "
                "FOUNDRY_PROJECT_ENDPOINT belongs to the same tenant."
            )
        elif status == 403 and code == "AgentDisabled":
            hint = "The agent is disabled. Enable it in the Foundry portal or REST API."
        elif status == 403:
            hint = HINT_FOUNDRY_RBAC
        elif status == 404:
            hint = (
                f"Agent '{agent_name}' or the project was not found. Check "
                "FOUNDRY_HOSTED_AGENT_NAME and FOUNDRY_PROJECT_ENDPOINT, or deploy the "
                "Hosted Agent with azd deploy."
            )
        elif status in (424, 500, 502, 503):
            hint = (
                "Check for startup failures or crashes. Open the agent's "
                "container logs in the Foundry portal and confirm the AZBRIEF_PROMPT_* "
                "specialist roster and model settings on the agent version."
            )
        elif status == 429:
            hint = "Throttled. Retry later or raise the model deployment's TPM quota."
        else:
            hint = "Inspect the Foundry request ID in the Foundry portal or support case."
        return _result(
            probe_id,
            "foundry",
            name,
            "failed",
            f"HTTP {status}" + (f" ({code})" if code else ""),
            target=target,
            hint=hint,
            response=response,
            error_code=code,
            request_id=_request_id(response),
            started=started,
        )

    async def _probe_version(
        self,
        client: httpx.AsyncClient,
        agent_url: str,
        headers: dict[str, str],
        target: str,
        latest: dict[str, Any],
    ) -> DiagnosticResult:
        configured = (self.settings.foundry_hosted_agent_version or "").strip()
        latest_version = str(latest.get("version") or "")
        started = time.monotonic()
        response: Optional[httpx.Response] = None
        version_payload: dict[str, Any] = latest
        if configured and configured != latest_version:
            response = await client.get(
                f"{agent_url}/versions/{quote(configured, safe='')}",
                params={"api-version": "v1"},
                headers=headers,
            )
            if response.status_code == 404:
                return _result(
                    "foundry_version",
                    "foundry",
                    "Hosted Agent version",
                    "failed",
                    f"Configured version {configured} does not exist (latest is "
                    f"{latest_version or 'unknown'}).",
                    target=target,
                    hint="Update FOUNDRY_HOSTED_AGENT_VERSION or redeploy the Hosted Agent.",
                    response=response,
                    error_code=json_error_code(response),
                    started=started,
                )
            if response.status_code != 200:
                return self._foundry_http_failure(
                    "foundry_version", "Hosted Agent version", target, response, started,
                    self.settings.foundry_hosted_agent_name or "",
                )
            version_payload = response.json() if response.content else {}
        version = str(version_payload.get("version") or configured or latest_version)
        state = str(version_payload.get("status") or "").casefold()
        label = f"version {version}" if version else "latest version"
        if configured and latest_version and configured != latest_version:
            label += f" (latest is {latest_version})"
        if state == "active":
            return _result(
                "foundry_version", "foundry", "Hosted Agent version", "ok",
                f"{label} is active", target=target, response=response, started=started,
            )
        if state == "creating":
            return _result(
                "foundry_version",
                "foundry",
                "Hosted Agent version",
                "warning",
                f"{label} is still provisioning (creating)",
                target=target,
                hint="Provisioning usually takes a few minutes; it fails after about 20 minutes.",
                response=response,
                started=started,
            )
        if state in ("failed", "deleting", "deleted"):
            error = version_payload.get("error")
            detail = ""
            if isinstance(error, dict):
                detail = safe_code(error.get("code"))
            return _result(
                "foundry_version",
                "foundry",
                "Hosted Agent version",
                "failed",
                f"{label} is {state}" + (f": {detail}" if detail else ""),
                target=target,
                hint=(
                    "Create a new Hosted Agent version (azd deploy) and check its build and "
                    "container logs."
                ),
                response=response,
                started=started,
            )
        return _result(
            "foundry_version",
            "foundry",
            "Hosted Agent version",
            "warning" if state else "skipped",
            f"{label} status is '{state}'" if state else f"{label}: status not reported",
            target=target,
            hint="Check the version status in the Foundry portal.",
            response=response,
            started=started,
        )

    async def _probe_specialists(
        self, client: httpx.AsyncClient, endpoint: str, headers: dict[str, str]
    ) -> list[DiagnosticResult]:
        specialists = self.settings.get_foundry_specialist_agents()
        if not specialists:
            return [
                _result(
                    "foundry_specialists",
                    "foundry",
                    "Specialist Prompt Agents",
                    "skipped",
                    "The roster is configured on the Hosted Agent (AZBRIEF_PROMPT_*), not on "
                    "this web app; the round-trip probe verifies the runtime builds it.",
                )
            ]
        started = time.monotonic()
        missing: list[str] = []
        denied: list[str] = []
        for spec in specialists:
            response = await client.get(
                f"{endpoint}/agents/{quote(spec.name, safe='')}",
                params={"api-version": "v1"},
                headers=headers,
            )
            if response.status_code == 404:
                missing.append(f"{spec.role}={spec.name}")
            elif response.status_code != 200:
                denied.append(f"{spec.role} HTTP {response.status_code}")
        if missing or denied:
            return [
                _result(
                    "foundry_specialists",
                    "foundry",
                    "Specialist Prompt Agents",
                    "failed",
                    _join_message(
                        f"Missing: {', '.join(missing)}" if missing else "",
                        f"Unreadable: {', '.join(denied)}" if denied else "",
                    ),
                    hint="Run python -m scripts.provision_foundry_agents --check.",
                    started=started,
                )
            ]
        return [
            _result(
                "foundry_specialists",
                "foundry",
                "Specialist Prompt Agents",
                "ok",
                f"{len(specialists)} specialist agents found",
                started=started,
            )
        ]

    async def _probe_roundtrip(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        settings = self.settings
        endpoint = settings.foundry_project_endpoint or ""
        name = settings.foundry_hosted_agent_name or ""
        probe_name = "Hosted Agent round trip"
        if not endpoint or not name:
            return [
                _result(
                    "foundry_roundtrip",
                    "foundry",
                    probe_name,
                    "skipped",
                    "Hosted Agent is not configured.",
                )
            ]
        target = f"{urlsplit(endpoint).hostname or ''} · agent {name} · Responses"
        token, skipped = self._token_or_skip(
            "foundry", "foundry_roundtrip", "foundry", probe_name, target
        )
        if skipped:
            return [skipped]
        started = time.monotonic()
        response = await client.post(
            hosted_agent_responses_endpoint(endpoint, name),
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": name,
                "input": json.dumps({"operation": "connectivity_probe"}),
                "store": False,
                "stream": False,
            },
            timeout=self._roundtrip_timeout_s,
        )
        request_id = _request_id(response)
        session_id = safe_id(response.headers.get("x-agent-session-id", ""))
        session_note = f"session {session_id}" if session_id else ""
        if response.status_code != 200:
            failure = self._foundry_http_failure(
                "foundry_roundtrip", probe_name, target, response, started, name
            )
            if session_note:
                failure.message = _join_message(failure.message, session_note)
            return [failure]
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        runtime_failure_hint = (
            "Check the Hosted Agent "
            "container logs and that the agent version sets all five distinct "
            "AZBRIEF_PROMPT_* specialist names and their models exist."
        )
        if isinstance(payload, dict) and (
            payload.get("status") == "failed" or isinstance(payload.get("error"), dict)
        ):
            error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            code = safe_code(error.get("code"))
            return [
                _result(
                    "foundry_roundtrip",
                    "foundry",
                    probe_name,
                    "failed",
                    _join_message(
                        "The Responses call failed inside the Hosted Agent"
                        + (f" ({code})" if code else ""),
                        session_note,
                    ),
                    target=target,
                    hint=runtime_failure_hint,
                    response=response,
                    error_code=code,
                    request_id=request_id,
                    started=started,
                )
            ]
        text = extract_response_text(payload) if isinstance(payload, dict) else ""
        try:
            wire = HostedAgentResponse.model_validate_json(text)
        except ValidationError:
            wire = None
        if (
            wire is not None
            and payload.get("status") == "completed"
            and wire.operation == "analyze_update"
            and wire.status == "failed"
            and wire.trace_id == INVALID_REQUEST_TRACE_ID
            and wire.error == "Invalid Hosted Agent request"
        ):
            return [
                _result(
                    "foundry_roundtrip",
                    "foundry",
                    probe_name,
                    "ok",
                    _join_message(
                        "Container started and the analysis runtime answered the probe "
                        "(no model call)",
                        session_note,
                    ),
                    target=target,
                    response=response,
                    request_id=request_id,
                    started=started,
                )
            ]
        return [
            _result(
                "foundry_roundtrip",
                "foundry",
                probe_name,
                "failed",
                _join_message(
                    "Unexpected Hosted Agent reply (probe contract did not match)",
                    session_note,
                ),
                target=target,
                hint=runtime_failure_hint,
                response=response,
                request_id=request_id,
                started=started,
            )
        ]

    # ---------------------------------------------------------------- storage

    def _storage_failure(
        self,
        probe_id: str,
        name: str,
        target: str,
        response: httpx.Response,
        started: float,
    ) -> DiagnosticResult:
        code = "" if response.is_success else blob_error_code(response)
        status = response.status_code
        if response.is_success:
            message = "Unexpected Blob Storage response; access could not be verified"
            hint = "Check the storage endpoint, private DNS and any outbound proxy."
        elif code == "AuthorizationPermissionMismatch":
            message, hint = "Identity lacks the required Blob data role", HINT_STORAGE_RBAC
        elif code in ("AuthorizationFailure", "AuthorizationSourceIPMismatch") or (
            status == 403 and not code
        ):
            message, hint = "Access denied; check the storage firewall", HINT_STORAGE_NETWORK
        elif status == 403:
            message, hint = "Access denied", HINT_STORAGE_RBAC
        elif status == 401 or code == "InvalidAuthenticationInfo":
            message = "Token rejected"
            hint = "Check AZURE_TENANT_ID and that the storage account is in the same tenant."
        elif code == "ResourceNotFound" or (status == 404 and not code):
            message = "Storage account or container not found"
            hint = "Check the account name in the URL setting."
        else:
            message, hint = "Unexpected response", "Check the storage account diagnostics logs."
        return _result(
            probe_id,
            "storage",
            name,
            "failed",
            f"HTTP {status} · {message}" + (f" ({code})" if code else ""),
            target=target,
            hint=hint,
            response=response,
            error_code=code,
            request_id=_request_id(response),
            started=started,
        )

    async def _probe_blob_read(
        self,
        client: httpx.AsyncClient,
        probe_id: str,
        name: str,
        raw_url: Optional[str],
        missing_message: str,
    ) -> list[DiagnosticResult]:
        try:
            url = validate_blob_object_url(raw_url or "", label=name)
        except ValueError as exc:
            return [
                _result(probe_id, "storage", name, "failed", safe_text(exc),
                        hint="Correct the Blob URL setting.")
            ]
        target = url
        token, skipped = self._token_or_skip("storage", probe_id, "storage", name, target)
        if skipped:
            return [skipped]
        started = time.monotonic()
        response = await client.head(url, headers=_blob_headers(token))
        if response.status_code == 200:
            if not response.headers.get("x-ms-blob-type"):
                return [self._storage_failure(probe_id, name, target, response, started)]
            modified = response.headers.get("last-modified", "")
            return [
                _result(
                    probe_id, "storage", name, "ok",
                    "Readable" + (f" · last modified {safe_text(modified, 40)}" if modified else ""),
                    target=target, response=response, request_id=_request_id(response),
                    started=started,
                )
            ]
        code = blob_error_code(response)
        if response.status_code == 404 and code == "BlobNotFound":
            return [
                _result(
                    probe_id, "storage", name, "ok", missing_message, target=target,
                    response=response, error_code=code, request_id=_request_id(response),
                    started=started,
                )
            ]
        if response.status_code == 404 and code == "ContainerNotFound":
            return [
                _result(
                    probe_id, "storage", name, "warning",
                    "Container does not exist yet; it is created on the first write.",
                    target=target,
                    hint="If the write probe fails too, create the container or grant write access.",
                    response=response, error_code=code, request_id=_request_id(response),
                    started=started,
                )
            ]
        return [self._storage_failure(probe_id, name, target, response, started)]

    async def _probe_archive(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        name = "Archive container"
        raw = self.settings.archive_blob_container_url
        if not raw:
            message = (
                "File backend (no network probe)"
                if self.settings.archive_file_path
                else "Archive storage is not configured."
            )
            return [_result("storage_archive", "storage", name, "skipped", message)]
        try:
            container = validate_blob_container_url(raw)
        except ValueError as exc:
            return [
                _result("storage_archive", "storage", name, "failed", safe_text(exc),
                        hint="Correct ARCHIVE_BLOB_CONTAINER_URL.")
            ]
        token, skipped = self._token_or_skip("storage", "storage_archive", "storage", name, container)
        if skipped:
            return [skipped]
        started = time.monotonic()
        response = await client.get(
            container,
            params={"restype": "container", "comp": "list", "maxresults": "1"},
            headers=_blob_headers(token),
        )
        if response.status_code == 200:
            try:
                listed = ET.fromstring(response.text).tag == "EnumerationResults"
            except ET.ParseError:
                listed = False
            if not listed:
                return [self._storage_failure("storage_archive", name, container, response, started)]
            return [
                _result("storage_archive", "storage", name, "ok", "Listable",
                        target=container, response=response,
                        request_id=_request_id(response), started=started)
            ]
        if response.status_code == 404 and blob_error_code(response) == "ContainerNotFound":
            return [
                _result(
                    "storage_archive", "storage", name, "warning",
                    "Container does not exist yet; it is created on the first write.",
                    target=container, response=response, error_code="ContainerNotFound",
                    hint="If the write probe fails too, create the container.",
                    request_id=_request_id(response), started=started,
                )
            ]
        return [self._storage_failure("storage_archive", name, container, response, started)]

    async def _probe_storage_write(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        name = "Write access"
        settings = self.settings
        source = (
            settings.checkpoint_blob_url
            or settings.archive_blob_container_url
            or self._admin_config_blob_url()
        )
        if not source:
            return [
                _result("storage_write", "storage", name, "skipped",
                        "No Blob-backed store is configured.")
            ]
        try:
            container = container_url_for_blob(source)
        except ValueError as exc:
            return [
                _result("storage_write", "storage", name, "failed", safe_text(exc),
                        hint="Correct the Blob URL settings.")
            ]
        url = f"{container}/{PROBE_BLOB_NAME}"
        token, skipped = self._token_or_skip("storage", "storage_write", "storage", name, url)
        if skipped:
            return [skipped]
        body = json.dumps(
            {
                "probe": PROBE_CALLER_APP,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
        ).encode("utf-8")
        started = time.monotonic()
        response = await client.put(
            url,
            content=body,
            headers=_blob_headers(
                token,
                {
                    "x-ms-blob-type": "BlockBlob",
                    "Content-Type": "application/json; charset=utf-8",
                },
            ),
        )
        if response.status_code == 201 and response.headers.get("ETag"):
            return [
                _result("storage_write", "storage", name, "ok",
                        f"Wrote {PROBE_BLOB_NAME} (overwritten on each run)",
                        target=url, response=response,
                        request_id=_request_id(response), started=started)
            ]
        if response.status_code == 404 and blob_error_code(response) == "ContainerNotFound":
            return [
                _result(
                    "storage_write", "storage", name, "failed",
                    "Container does not exist and this probe does not create it.",
                    target=url, response=response, error_code="ContainerNotFound",
                    hint=(
                        "Create the 'azbrief' container or let a run create it; container "
                        "creation needs Storage Blob Data Contributor."
                    ),
                    request_id=_request_id(response), started=started,
                )
            ]
        return [self._storage_failure("storage_write", name, url, response, started)]

    # -------------------------------------------------------------- key vault

    async def _app_service_reference_statuses(
        self, client: httpx.AsyncClient
    ) -> tuple[dict[str, tuple[str, str]], Optional[DiagnosticResult]]:
        site = self._app_service_site()
        token = self._tokens.get("arm")
        if site and "arm" in self._token_errors:
            return {}, _result(
                "key_vault_app_service",
                "key_vault",
                "App Service reference status",
                "warning",
                "ARM token unavailable; App Service references could not be verified.",
                hint="Check Managed identity or deploy AZBRIEF_KEY_VAULT_REFERENCES.",
            )
        if not site or not token:
            return {}, None
        subscription, group, name = site
        url = (
            f"{ARM_ENDPOINT}/subscriptions/{subscription}/resourceGroups/{quote(group)}"
            f"/providers/Microsoft.Web/sites/{quote(name)}/config/configreferences/appsettings"
        )
        started = time.monotonic()
        try:
            response = await client.get(
                url,
                params={"api-version": APP_SERVICE_API_VERSION},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            message, hint = classify_request_error(exc)
            return {}, _result(
                "key_vault_app_service", "key_vault", "App Service reference status",
                "warning", message, hint=hint, started=started,
            )
        if response.status_code != 200:
            return {}, _result(
                "key_vault_app_service",
                "key_vault",
                "App Service reference status",
                "warning",
                f"HTTP {response.status_code}; the site's Key Vault references could not be verified.",
                target=f"site {name}",
                hint=(
                    "Deploy the current App Service template with AZBRIEF_KEY_VAULT_REFERENCES "
                    "or check access to the site's configreferences/appsettings in ARM."
                ),
                response=response,
                error_code=json_error_code(response),
                request_id=_request_id(response),
                started=started,
            )
        statuses: dict[str, tuple[str, str]] = {}
        try:
            payload = response.json()
        except ValueError:
            payload = None
        items = payload.get("value") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return {}, _result(
                "key_vault_app_service",
                "key_vault",
                "App Service reference status",
                "warning",
                "ARM returned an unexpected reference collection.",
                response=response,
                request_id=_request_id(response),
                started=started,
            )
        for item in items:
            if not isinstance(item, dict):
                continue
            setting = str(item.get("name") or item.get("id") or "").rsplit("/", 1)[-1]
            properties = item.get("properties") or {}
            if not safe_code(setting) or not isinstance(properties, dict):
                continue
            raw = properties.get("reference")
            if not isinstance(raw, str) or not raw:
                vault = properties.get("vaultName") or ""
                secret = properties.get("secretName") or ""
                version = properties.get("secretVersion")
                pin = f";SecretVersion={version}" if version else ""
                raw = f"@Microsoft.KeyVault(VaultName={vault};SecretName={secret}{pin})"
            statuses[setting] = (safe_code(properties.get("status")), raw)
        return statuses, None

    async def _probe_key_vault(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        unresolved = dict(self._unresolved_references())
        statuses, status_note = await self._app_service_reference_statuses(client)
        references = {key: raw for key, (_, raw) in statuses.items()}
        references.update(self._bindings or {})
        references.update(unresolved)
        results: list[DiagnosticResult] = []
        if self._bindings is None:
            results.append(
                _result(
                    "key_vault_metadata",
                    "key_vault",
                    "Key Vault configuration",
                    "failed",
                    "AZBRIEF_KEY_VAULT_REFERENCES is not a valid reference map.",
                    hint="Redeploy the App Service template. Include references only, not secret values.",
                )
            )
        if status_note is not None:
            results.append(status_note)
        if not references and not results:
            results.append(
                _result(
                    "key_vault_references",
                    "key_vault",
                    "Key Vault references",
                    "skipped",
                    "No Key Vault target identified. No vault was contacted.",
                    hint="If this app uses Key Vault, check AZBRIEF_KEY_VAULT_REFERENCES.",
                )
            )
        probes = [
            self._probe_reference(
                client, setting, raw, statuses.get(setting, ("", ""))[0], setting in unresolved
            )
            for setting, raw in sorted(references.items())
        ]
        results.extend(await asyncio.gather(*probes))
        return results

    async def _probe_reference(
        self,
        client: httpx.AsyncClient,
        setting: str,
        raw: str,
        app_service_status: str,
        unresolved: bool,
    ) -> DiagnosticResult:
        probe_id = f"key_vault_{setting.lower()}"
        name = f"{setting} reference"
        status_note = f"App Service status {app_service_status}" if app_service_status else ""
        url = _vault_secret_url(raw)
        if not url:
            return _result(
                probe_id,
                "key_vault",
                name,
                "failed",
                _join_message("The reference syntax could not be parsed", status_note),
                hint="Use @Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/<name>).",
            )
        target = url.removeprefix("https://")
        problem = ""
        if unresolved:
            problem = f"{setting} is still the literal Key Vault reference"
        elif app_service_status and app_service_status.casefold() != "resolved":
            problem = "App Service could not resolve the reference"
        elif setting in (self._bindings or {}):
            field = _KNOWN_SECRET_SETTINGS.get(setting)
            value = getattr(self.settings, field) if field else self._environ.get(setting)
            if not (value or "").strip():
                problem = f"{setting} is empty in this app"
        token = self._tokens.get("key_vault")
        if not token:
            return _result(
                probe_id,
                "key_vault",
                name,
                "failed",
                _join_message(
                    problem, status_note, "vault not probed: Key Vault token request failed"
                ),
                target=target,
                hint="Check the Key Vault token under Managed identity.",
            )
        started = time.monotonic()
        try:
            # 버전 목록 권한과 실제 GET 권한은 다릅니다. 성공 응답 본문은 읽지 않습니다.
            async with client.stream(
                "GET",
                url,
                params={"api-version": KEY_VAULT_API_VERSION},
                headers={"Authorization": f"Bearer {token}"},
            ) as response:
                code = ""
                if response.is_error:
                    await response.aread()
                    code = json_error_code(response)
        except httpx.HTTPError as exc:
            message, hint = classify_request_error(exc)
            return _result(
                probe_id,
                "key_vault",
                name,
                "failed",
                _join_message(problem, status_note, f"vault probe: {message}"),
                target=target,
                hint=hint,
                started=started,
            )
        status: DiagnosticStatus = "failed"
        media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if response.status_code == 200 and media_type == "application/json":
            vault_note = "this identity can read the secret now"
            status = "failed" if problem else "ok"
            hint = "Check the app setting and keyVaultReferenceIdentity. " + HINT_KV_REFRESH
        elif response.status_code == 200:
            vault_note = "unexpected non-JSON reply from the vault endpoint"
            hint = "Check the vault hostname, DNS and any outbound proxy."
        elif code in ("ForbiddenByFirewall", "ForbiddenByConnection"):
            vault_note, hint = "the vault firewall rejected this app", HINT_KV_NETWORK
        elif code in ("SecretDisabled", "SecretExpired", "SecretNotYetValid"):
            vault_note, hint = "the secret is not usable", "Check the secret version and validity."
        elif code == "ForbiddenByRbac":
            vault_note, hint = "the identity lacks secret read permission", HINT_KV_RBAC
        elif response.status_code == 403:
            vault_note = "the vault denied access"
            hint = "Check the vault network rules and the identity's secret read permission."
        elif response.status_code == 404:
            vault_note = "the secret does not exist in the vault"
            hint = "Create the secret or correct the secret name in the reference."
        elif response.status_code == 401:
            vault_note = "the vault rejected the token"
            hint = "Check that the vault is in the identity's tenant (AZURE_TENANT_ID)."
        else:
            vault_note = f"vault answered HTTP {response.status_code}"
            hint = "Check Key Vault availability and request logs using the request ID."
        return _result(
            probe_id,
            "key_vault",
            name,
            status,
            _join_message(problem, status_note, vault_note),
            target=target,
            hint=hint,
            response=response,
            error_code=code,
            request_id=_request_id(response),
            started=started,
        )

    # ------------------------------------------------------------------- mail

    async def _probe_mail(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        mode = self._mail_mode()
        if self._send_test_email and mode != "logic_app":
            return [
                _result(
                    "mail_delivery",
                    "mail",
                    "Test email submission",
                    "failed",
                    "Test email was not sent: the Logic App relay is not enabled.",
                    hint="Check MAIL_ENABLED and MAIL_LOGIC_APP_URL.",
                )
            ]
        if mode == "disabled":
            return [
                _result("mail_transport", "mail", "Mail transport", "skipped",
                        "MAIL_ENABLED=false; reports are written to the log instead of sent.")
            ]
        if mode == "unconfigured":
            return [
                _result(
                    "mail_transport", "mail", "Mail transport", "failed",
                    "MAIL_ENABLED=true but neither MAIL_LOGIC_APP_URL nor EMAIL_SENDER_ADDRESS is set.",
                    hint="Configure the shared Logic App relay or Graph sendMail sender.",
                )
            ]
        if mode == "graph":
            return [self._probe_graph_mail()]
        trigger = await self._probe_logic_app(client)
        recipient_hint = "Set EMAIL_RECIPIENT_ADDRESS to one test mailbox."
        if trigger.status != "ok":
            delivery = _result(
                "mail_delivery",
                "mail",
                "Test email submission",
                "skipped",
                "No test email submitted. The trigger check did not pass.",
            )
        elif not self._send_test_email:
            delivery = _result(
                "mail_delivery",
                "mail",
                "Test email submission",
                "skipped",
                "Not tested. Trigger validation does not verify sender policy or delivery.",
                hint=(
                    "Select Send one test email and run diagnostics again."
                    if has_test_recipient(self.settings)
                    else recipient_hint
                ),
            )
        elif not has_test_recipient(self.settings):
            delivery = _result(
                "mail_delivery",
                "mail",
                "Test email submission",
                "failed",
                "No test email submitted. A single default recipient is required.",
                hint=recipient_hint,
            )
        else:
            delivery = await self._probe_logic_app(client, submit=True)
        return [trigger, delivery]

    def _probe_graph_mail(self) -> DiagnosticResult:
        sender = (self.settings.email_sender_address or "").strip()
        name = "Graph sendMail permission"
        target = f"graph.microsoft.com · sender {sender}"
        token, skipped = self._token_or_skip("graph", "mail_graph", "mail", name, target)
        if skipped:
            return skipped
        roles = token_roles(token)
        if "Mail.Send" in roles:
            return _result(
                "mail_graph", "mail", name, "ok",
                "The managed identity token carries the Mail.Send application role "
                "(an Exchange application access policy can still restrict the mailbox).",
                target=target,
            )
        return _result(
            "mail_graph",
            "mail",
            name,
            "failed",
            "The managed identity token has no Mail.Send application role"
            + (f" (roles: {', '.join(safe_code(r) for r in roles if safe_code(r))})" if roles else ""),
            target=target,
            hint=(
                "Assign the Microsoft Graph application permission Mail.Send to the managed "
                "identity's service principal; tokens are cached, so restart the app afterwards."
            ),
        )

    async def _probe_logic_app(
        self, client: httpx.AsyncClient, *, submit: bool = False
    ) -> DiagnosticResult:
        settings = self.settings
        name = "Test email submission" if submit else "Logic App trigger"
        probe_id = "mail_delivery" if submit else "mail_logic_app"
        raw = (settings.mail_logic_app_url or "").strip()
        if is_unresolved_keyvault_reference(raw):
            return _result(
                probe_id,
                "mail",
                name,
                "failed",
                "MAIL_LOGIC_APP_URL is an unresolved Key Vault reference; mail cannot be sent.",
                hint="See the Key Vault access group for the cause.",
            )
        if not valid_relay_url(raw):
            return _result(
                probe_id,
                "mail",
                name,
                "failed",
                "MAIL_LOGIC_APP_URL is not a valid HTTPS callback URL.",
                hint="Store the workflow's full HTTPS callback URL in the setting or secret.",
            )
        target = url_host(raw)
        token = None
        if (settings.mail_logic_app_audience or "").strip():
            token, skipped = self._token_or_skip("logic_app", probe_id, "mail", name, target)
            if skipped:
                return skipped
        message_id = uuid.uuid4().hex
        payload: dict[str, Any] = {"messageId": message_id}
        if submit:
            payload.update(
                senderAddress=settings.email_sender_address,
                recipients={"to": [{"address": (settings.email_recipient_address or "").strip()}]},
                content={
                    "subject": "[AzBrief] 메일 발송 진단",
                    "plainText": "관리자가 AzBrief에서 요청한 메일 발송 테스트입니다.",
                },
            )
        started = time.monotonic()
        try:
            response = await asyncio.wait_for(
                post_logic_app_request(client, raw, payload, token), self._probe_timeout_s
            )
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            message, hint = classify_request_error(exc)
            return _result(
                probe_id,
                "mail",
                name,
                "failed",
                message,
                target=target,
                hint=(
                    hint + " For a private Logic App also check privatelink.azurewebsites.net "
                    "and its access restrictions."
                    + (
                        " Check run history before retrying; submission is unknown."
                        if submit
                        else ""
                    )
                ),
                started=started,
            )
        try:
            data = response.json()
        except ValueError:
            data = None
        body = data if isinstance(data, dict) else {}
        run_id = safe_id(body.get("runId")) or safe_id(response.headers.get("x-ms-workflow-run-id"))
        code = json_error_code(response)
        status = response.status_code
        outcome: DiagnosticStatus = "failed"
        message = f"HTTP {status}" + (f" ({code})" if code else "")
        hint = "Check the Logic App run history and its application logs."
        if body.get("status") == "rejected":
            message += " · Workflow rejected the request."
            hint = (
                "Check MAIL_ALLOWED_CALLERS for azbrief, MAIL_ALLOWED_SENDERS, "
                "MAIL_DEFAULT_SENDER and the relay request schema."
            )
        elif body.get("status") == "failed":
            message += " · Workflow failed."
            backend_code = (
                body.get("connectorStatusCode")
                or body.get("graphStatusCode")
                or body.get("acsStatusCode")
            )
            if re.fullmatch(r"[1-5][0-9]{2}", str(backend_code)):
                message += f" Mail backend HTTP {backend_code}."
            hint = (
                "Check MAIL_DEFAULT_SENDER in the workflow settings."
                if status == 503
                else "Check the Send_mail action, Office 365 connection or Graph Mail.Send permission."
            )
        elif (
            status == 400
            and not submit
            and isinstance(body.get("error"), dict)
            and body["error"].get("code") == "TriggerInputSchemaMismatch"
        ):
            outcome = "ok"
            message = "Trigger reached. It rejected the missing mail fields as expected."
        elif status == 400:
            hint = "Unexpected request error. Check the callback URL, trigger schema and caller policy."
        elif 200 <= status < 300:
            if not submit:
                outcome = "warning"
                message = "The relay accepted a payload without recipients or content."
                hint = "Check the workflow URL and enable Request trigger schema validation."
            elif (
                status == 202
                and body.get("status") == "accepted"
                and body.get("messageId") == message_id
                and body.get("backend") in ("office365", "graph", "acs")
            ):
                outcome = "ok"
                message = (
                    f"Submission accepted by {body['backend']}. "
                    "Check the default recipient's inbox to confirm delivery."
                )
            else:
                outcome = "warning"
                message = "Workflow answered, but mail submission is unconfirmed."
                hint = "Check run history and the mailbox before retrying to avoid duplicate mail."
        elif status in (401, 403):
            hint = (
                "The callback signature (sig) is invalid or regenerated, the audience token "
                "was rejected, or Logic App access restrictions block this app. Store the "
                "current callback URL in the secret and refresh the reference."
            )
        elif status == 404:
            hint = "The workflow or trigger was not found or is disabled; check the callback URL."
        return _result(
            probe_id,
            "mail",
            name,
            outcome,
            message,
            target=target,
            hint=hint,
            response=response,
            error_code=code,
            request_id=run_id or _request_id(response),
            started=started,
        )

    # ---------------------------------------------------------------- network

    async def _probe_network(self, client: httpx.AsyncClient) -> list[DiagnosticResult]:
        name = "Azure Update RSS feed"
        target = urlsplit(AZURE_UPDATE_RSS_URL).hostname or ""
        started = time.monotonic()
        response = await client.get(AZURE_UPDATE_RSS_URL)
        if response.status_code == 200:
            updates = AzureUpdateParser().parse_feed(response.text)
            if not updates:
                return [
                    _result(
                        "network_rss",
                        "network",
                        name,
                        "warning",
                        "HTTP 200 but no Azure updates could be parsed.",
                        hint="Check for an empty RSS feed or a proxy returning an HTML page.",
                        target=target,
                        response=response,
                        started=started,
                    )
                ]
            return [
                _result(
                    "network_rss",
                    "network",
                    name,
                    "ok",
                    f"Parsed {len(updates)} updates ({len(response.content):,} bytes)",
                    target=target,
                    response=response,
                    started=started,
                )
            ]
        return [
            _result(
                "network_rss", "network", name, "failed", f"HTTP {response.status_code}",
                target=target,
                hint=(
                    "Outbound internet is filtered. With vnetRouteAllEnabled=true the "
                    "integration subnet needs a NAT gateway or firewall rule for www.microsoft.com."
                ),
                response=response, started=started,
            )
        ]

    # ----------------------------------------------------------------- runner

    async def _guard(
        self,
        probe_id: str,
        group: str,
        name: str,
        probe: Awaitable[list[DiagnosticResult]],
        timeout_s: float,
        target: str = "",
    ) -> list[DiagnosticResult]:
        started = time.monotonic()
        try:
            return await asyncio.wait_for(probe, timeout_s)
        except Exception as exc:
            message, hint = classify_request_error(exc)
            if isinstance(exc, asyncio.TimeoutError):
                message = f"No answer within {timeout_s:g}s"
                if probe_id == "foundry_roundtrip":
                    hint = (
                        "A cold start can take minutes. Retry once; if it persists, check the "
                        "Hosted Agent container logs."
                    )
            elif not isinstance(exc, httpx.HTTPError):
                message = f"Probe error ({type(exc).__name__})"
                hint = "See the admin_diagnostic_probe event in the web app log stream."
            logger.warning(
                "admin_diagnostic_probe_error",
                probe=probe_id,
                error_type=type(exc).__name__,
            )
            return [
                _result(
                    probe_id, group, name, "failed", message, target=target, hint=hint,
                    started=started,
                )
            ]

    async def run(self) -> DiagnosticsReport:
        """Run every applicable probe and return a grouped, secret-free report."""
        started = time.monotonic()
        settings = self.settings
        references = self._unresolved_references()
        identity_results = await self._acquire_tokens(self._required_scopes(references))

        foundry_host = url_host(settings.foundry_project_endpoint)
        mail_host = url_host(settings.mail_logic_app_url)
        admin_config_url = self._admin_config_blob_url()
        storage_host = url_host(
            settings.checkpoint_blob_url
            or settings.archive_blob_container_url
            or admin_config_url
        )
        timeout = httpx.Timeout(self._probe_timeout_s)
        async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
            probes: list[Awaitable[list[DiagnosticResult]]] = [
                self._guard("foundry_agent", "foundry", "Hosted Agent definition",
                            self._probe_foundry(client), self._probe_timeout_s * 3,
                            foundry_host),
                self._guard("foundry_roundtrip", "foundry", "Hosted Agent round trip",
                            self._probe_roundtrip(client), self._roundtrip_timeout_s + 5,
                            foundry_host),
                self._guard("key_vault_references", "key_vault", "Key Vault references",
                            self._probe_key_vault(client), self._probe_timeout_s * 3),
                self._guard("mail_transport", "mail", "Mail transport",
                            self._probe_mail(client), self._probe_timeout_s * 2 + 1, mail_host),
                self._guard("network_rss", "network", "Azure Update RSS feed",
                            self._probe_network(client), self._probe_timeout_s,
                            urlsplit(AZURE_UPDATE_RSS_URL).hostname or ""),
                self._guard("storage_archive", "storage", "Archive container",
                            self._probe_archive(client), self._probe_timeout_s,
                            url_host(settings.archive_blob_container_url)),
                self._guard("storage_write", "storage", "Write access",
                            self._probe_storage_write(client), self._probe_timeout_s,
                            storage_host),
            ]
            if settings.checkpoint_blob_url:
                probes.append(
                    self._guard(
                        "storage_checkpoint", "storage", "Digest checkpoint blob",
                        self._probe_blob_read(
                            client, "storage_checkpoint", "Digest checkpoint blob",
                            settings.checkpoint_blob_url,
                            "Reachable; the blob is created after the first scheduled digest.",
                        ),
                        self._probe_timeout_s,
                        url_host(settings.checkpoint_blob_url),
                    )
                )
            if admin_config_url:
                if settings.admin_configuration_source == "environment":
                    admin_name = "Scheduler state blob"
                    admin_missing = "Reachable; the blob is created on the first scheduled run."
                else:
                    admin_name = "Admin configuration blob"
                    admin_missing = "Reachable; the blob is created on the first Admin save."
                probes.append(
                    self._guard(
                        "storage_admin_config", "storage", admin_name,
                        self._probe_blob_read(
                            client, "storage_admin_config", admin_name,
                            admin_config_url, admin_missing,
                        ),
                        self._probe_timeout_s,
                        url_host(admin_config_url),
                    )
                )
            gathered = await asyncio.gather(*probes)

        results = identity_results + [result for batch in gathered for result in batch]
        for result in results:
            logger.info(
                "admin_diagnostic_probe",
                probe=result.id,
                group=result.group,
                status=result.status,
                status_code=result.status_code,
                error_code=result.error_code or None,
                request_id=result.request_id or None,
                latency_ms=result.latency_ms,
                message=result.message,
            )

        groups: list[DiagnosticGroup] = []
        for group_id, title in GROUP_TITLES.items():
            members = [result for result in results if result.group == group_id]
            if members:
                groups.append(
                    DiagnosticGroup(
                        id=group_id,
                        title=title,
                        status=worst_status(result.status for result in members),
                        results=members,
                    )
                )
        counts = {status: 0 for status in ("ok", "warning", "failed", "skipped")}
        for result in results:
            counts[result.status] += 1
        report = DiagnosticsReport(
            ok=counts["failed"] == 0,
            checked_at=datetime.now(timezone.utc),
            duration_ms=int((time.monotonic() - started) * 1000),
            counts=counts,
            groups=groups,
        )
        logger.info(
            "admin_diagnostics_completed",
            ok=report.ok,
            duration_ms=report.duration_ms,
            **{f"{status}_count": count for status, count in counts.items()},
        )
        return report


def _blob_headers(token: str, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "x-ms-version": BLOB_API_VERSION,
        "x-ms-client-request-id": f"{PROBE_CALLER_APP}-{int(time.time() * 1000)}",
    }
    if extra:
        headers.update(extra)
    return headers


def _join_message(*parts: str) -> str:
    return " · ".join(part for part in parts if part)


_run_lock = asyncio.Lock()


def diagnostics_running() -> bool:
    """Return whether a diagnostics run is already in progress in this process."""
    return _run_lock.locked()


async def run_admin_diagnostics(
    settings: Optional[Settings] = None,
    **kwargs: Any,
) -> DiagnosticsReport:
    """Run diagnostics once at a time per process (the round trip starts compute)."""
    async with _run_lock:
        return await AdminDiagnostics(settings, **kwargs).run()
