"""Tests for the live, on-demand Admin connectivity diagnostics."""

import asyncio
import base64
import json
import time
from types import SimpleNamespace
from typing import Any, Callable, Optional, Union
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from src.admin.diagnostics import (
    FOUNDRY_SCOPE,
    GRAPH_SCOPE,
    HINT_FOUNDRY_RBAC,
    HINT_KV_NETWORK,
    HINT_KV_RBAC,
    HINT_KV_REFRESH,
    HINT_PRIVATE_DNS,
    HINT_STORAGE_NETWORK,
    HINT_STORAGE_RBAC,
    KEY_VAULT_SCOPE,
    AdminDiagnostics,
    DiagnosticResult,
    DiagnosticsReport,
    blob_error_code,
    diagnostics_running,
    parse_keyvault_reference,
    run_admin_diagnostics,
    safe_text,
    token_roles,
    worst_status,
)
from src.config import Settings, get_settings

ENDPOINT = "https://acct.services.ai.azure.com/api/projects/proj"
FOUNDRY_HOST = "acct.services.ai.azure.com"
AGENT_PATH = "/api/projects/proj/agents/azbrief-hosted"
RESPONSES_PATH = f"{AGENT_PATH}/endpoint/protocols/openai/responses"
BLOB_HOST = "stazb.blob.core.windows.net"
CHECKPOINT_URL = f"https://{BLOB_HOST}/azbrief/state/checkpoint.json"
ADMIN_CONFIG_URL = f"https://{BLOB_HOST}/azbrief/state/admin-config.json"
RUN_STATE_URL = f"https://{BLOB_HOST}/azbrief/state/automatic-run-state.json"
PROBE_PATH = "/azbrief/state/diagnostics-probe.json"
LOGIC_APP_HOST = "la-mail.azurewebsites.net"
LOGIC_APP_URL = (
    f"https://{LOGIC_APP_HOST}/api/send-mail/triggers/When_a_HTTP_request_is_received/invoke"
    "?api-version=2022-05-01&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=SECRETSIG"
)
KV_HOST = "kv-azb.vault.azure.net"
KV_REFERENCE = f"@Microsoft.KeyVault(SecretUri=https://{KV_HOST}/secrets/api-key)"
RSS_HOST = "www.microsoft.com"
RSS_PATH = "/releasecommunications/api/v2/azure/rss"
SECRET_TOKEN = "SECRET-TOKEN-VALUE"
SUBSCRIPTION = "00000000-0000-0000-0000-000000000001"

Handler = Callable[[httpx.Request], Any]


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "azure_tenant_id": "tenant",
        "azure_client_id": "11111111-1111-1111-1111-111111111111",
        "azbrief_managed_identity_client_id": None,
        "foundry_project_endpoint": ENDPOINT,
        "foundry_hosted_agent_name": "azbrief-hosted",
        "foundry_hosted_agent_version": None,
        "foundry_coordinator_agent_name": None,
        "foundry_resource_graph_agent_name": None,
        "foundry_azure_api_agent_name": None,
        "foundry_report_writer_agent_name": None,
        "foundry_quality_reviewer_agent_name": None,
        "checkpoint_blob_url": CHECKPOINT_URL,
        "admin_config_blob_url": None,
        "archive_blob_container_url": None,
        "archive_file_path": None,
        "mail_enabled": False,
        "mail_logic_app_url": None,
        "mail_logic_app_audience": None,
        "email_sender_address": None,
        "email_recipient_address": None,
        "azbrief_key_vault_references": None,
        "api_key": "plain-api-key",
        "admin_password": None,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _jwt(claims: dict[str, Any]) -> str:
    def segment(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    return f"{segment({'alg': 'none'})}.{segment(claims)}.signature"


class FakeCredential:
    """Synchronous azure-identity stand-in that records requested scopes."""

    def __init__(
        self,
        tokens: Optional[dict[str, str]] = None,
        fail: tuple[str, ...] = (),
    ) -> None:
        self.tokens = tokens or {}
        self.fail = set(fail)
        self.scopes: list[str] = []
        self.closed = False

    def get_token(self, scope: str) -> SimpleNamespace:
        self.scopes.append(scope)
        if scope in self.fail:
            raise RuntimeError(
                "ManagedIdentityCredential failed: https://login.example/token?client_secret=x"
            )
        return SimpleNamespace(
            token=self.tokens.get(scope, SECRET_TOKEN), expires_on=time.time() + 3600
        )

    def close(self) -> None:
        self.closed = True


class FakeAzure:
    """Route probe requests by method, host, and path to canned responses."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str, str], Handler] = {}
        self.requests: list[httpx.Request] = []

    def on(
        self,
        method: str,
        url: str,
        status: int = 200,
        *,
        json_body: Any = None,
        text: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
        handler: Optional[Handler] = None,
    ) -> "FakeAzure":
        parts = urlsplit(url)
        key = (method, parts.hostname or "", parts.path)
        if handler is None:

            def handler(_request: httpx.Request) -> httpx.Response:
                if json_body is not None:
                    return httpx.Response(status, json=json_body, headers=headers)
                return httpx.Response(status, text=text or "", headers=headers)

        self.routes[key] = handler
        return self

    def __call__(self, request: httpx.Request) -> Any:
        self.requests.append(request)
        key = (request.method, request.url.host, request.url.path)
        handler = self.routes.get(key)
        if handler is None:
            return httpx.Response(599, text=f"unrouted {key}")
        return handler(request)

    def find(self, method: str, path: str) -> httpx.Request:
        return next(r for r in self.requests if r.method == method and r.url.path == path)


def _agent_payload(status: str = "active", kind: str = "hosted", version: str = "3") -> dict:
    return {
        "object": "agent",
        "name": "azbrief-hosted",
        "versions": {
            "latest": {"version": version, "status": status, "definition": {"kind": kind}}
        },
    }


def _contract_reply(trace_id: str = "invalid-request") -> dict:
    wire = {
        "operation": "analyze_update",
        "status": "failed",
        "trace_id": trace_id,
        "error": "Invalid Hosted Agent request",
    }
    return {
        "status": "completed",
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(wire)}]}
        ],
    }


def _healthy_azure() -> FakeAzure:
    return (
        FakeAzure()
        .on("GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}", json_body=_agent_payload())
        .on(
            "POST",
            f"https://{FOUNDRY_HOST}{RESPONSES_PATH}",
            json_body=_contract_reply(),
            headers={"x-agent-session-id": "sess-123", "apim-request-id": "req-abc"},
        )
        .on(
            "HEAD",
            CHECKPOINT_URL,
            404,
            headers={"x-ms-error-code": "BlobNotFound", "x-ms-request-id": "blob-req-1"},
        )
        .on(
            "HEAD",
            ADMIN_CONFIG_URL,
            headers={
                "last-modified": "Mon, 01 Jan 2026 00:00:00 GMT",
                "x-ms-blob-type": "BlockBlob",
            },
        )
        .on("PUT", f"https://{BLOB_HOST}{PROBE_PATH}", 201, headers={"ETag": '"0xABC"'})
        .on(
            "GET",
            f"https://{RSS_HOST}{RSS_PATH}",
            text="<rss><channel><item><title>Update</title><guid>123</guid></item></channel></rss>",
        )
    )


async def _run(
    settings: Settings,
    azure: FakeAzure,
    credential: Union[FakeCredential, Callable[[], Any], None] = None,
    environ: Optional[dict[str, str]] = None,
    **kwargs: Any,
) -> tuple[DiagnosticsReport, dict[str, DiagnosticResult]]:
    if callable(credential) and not isinstance(credential, FakeCredential):
        factory = credential
    else:
        chosen = credential or FakeCredential()

        def factory() -> FakeCredential:
            return chosen

    report = await AdminDiagnostics(
        settings,
        credential_factory=factory,
        transport=httpx.MockTransport(azure),
        environ=environ or {},
        **kwargs,
    ).run()
    results = {result.id: result for group in report.groups for result in group.results}
    return report, results


class TestHelpers:
    def test_parse_keyvault_reference_supports_both_forms(self):
        assert parse_keyvault_reference(KV_REFERENCE) == (KV_HOST, "api-key")
        assert parse_keyvault_reference(
            f"@Microsoft.KeyVault(SecretUri=https://{KV_HOST}/secrets/api-key/abc123)"
        ) == (KV_HOST, "api-key")
        assert parse_keyvault_reference(
            "@Microsoft.KeyVault(VaultName=KV-Azb;SecretName=mail-url)"
        ) == ("kv-azb.vault.azure.net", "mail-url")
        assert parse_keyvault_reference("@Microsoft.KeyVault(SecretUri=http://x/keys/k)") == (
            "",
            "",
        )
        assert parse_keyvault_reference("not a reference") == ("", "")

    def test_token_roles_decodes_the_unverified_payload(self):
        assert token_roles(_jwt({"roles": ["Mail.Send", 7]})) == ["Mail.Send"]
        assert token_roles(_jwt({"aud": "x"})) == []
        assert token_roles("garbage") == []

    def test_safe_text_strips_urls_and_query_strings(self):
        text = safe_text("failed calling https://host/path?sig=abc with ?token=xyz now")
        assert "sig=" not in text
        assert "token=" not in text
        assert "https://" not in text
        assert "<url>" in text
        assert len(safe_text("x" * 500, limit=40)) == 40

    def test_blob_error_code_reads_header_then_xml_body(self):
        assert blob_error_code(httpx.Response(403, headers={"x-ms-error-code": "AuthorizationFailure"})) == "AuthorizationFailure"
        xml = "<?xml version='1.0'?><Error><Code>ContainerNotFound</Code></Error>"
        assert blob_error_code(httpx.Response(404, text=xml)) == "ContainerNotFound"
        assert blob_error_code(httpx.Response(500)) == ""

    def test_worst_status_orders_by_severity(self):
        assert worst_status(["ok", "skipped", "warning"]) == "warning"
        assert worst_status(["ok", "failed", "warning"]) == "failed"
        assert worst_status([]) == "skipped"


class TestHealthyDeployment:
    async def test_every_configured_dependency_reports_ok(self):
        azure = _healthy_azure()
        credential = FakeCredential()

        report, results = await _run(_settings(), azure, credential)

        assert report.ok is True
        assert report.counts["failed"] == 0
        assert [group.id for group in report.groups] == [
            "identity",
            "foundry",
            "storage",
            "key_vault",
            "mail",
            "network",
        ]
        assert results["identity_foundry"].status == "ok"
        assert results["identity_storage"].status == "ok"
        assert results["foundry_agent"].message == "Agent found · kind hosted · latest version 3"
        assert results["foundry_version"].status == "ok"
        assert results["foundry_specialists"].status == "skipped"
        roundtrip = results["foundry_roundtrip"]
        assert roundtrip.status == "ok"
        assert "no model call" in roundtrip.message
        assert "session sess-123" in roundtrip.message
        assert roundtrip.request_id == "req-abc"
        assert results["storage_checkpoint"].status == "ok"
        assert results["storage_checkpoint"].error_code == "BlobNotFound"
        admin_config = results["storage_admin_config"]
        assert admin_config.status == "ok"
        assert admin_config.name == "Admin configuration blob"
        assert admin_config.target == ADMIN_CONFIG_URL
        assert admin_config.message.startswith("Readable · last modified")
        assert results["storage_write"].status == "ok"
        assert results["storage_archive"].status == "skipped"
        assert results["key_vault_references"].status == "skipped"
        assert results["mail_transport"].status == "skipped"
        assert results["network_rss"].status == "ok"
        assert all(result.hint == "" for result in results.values() if result.status == "ok")
        assert set(credential.scopes) == {FOUNDRY_SCOPE, "https://storage.azure.com/.default"}
        assert credential.closed is True

    async def test_roundtrip_sends_an_invalid_contract_payload_without_storing_it(self):
        azure = _healthy_azure()

        await _run(_settings(), azure)

        body = json.loads(azure.find("POST", RESPONSES_PATH).content)
        assert body["model"] == "azbrief-hosted"
        assert body["store"] is False
        assert json.loads(body["input"]) == {"operation": "connectivity_probe"}

    async def test_write_probe_overwrites_one_fixed_blob(self):
        azure = _healthy_azure()

        await _run(_settings(), azure)

        put = azure.find("PUT", PROBE_PATH)
        assert put.headers["x-ms-blob-type"] == "BlockBlob"
        assert put.headers["authorization"] == f"Bearer {SECRET_TOKEN}"
        assert SECRET_TOKEN not in put.content.decode()


class TestFoundry:
    async def test_rbac_denial_points_to_azure_ai_user(self):
        error = {"error": {"code": "PermissionDenied", "message": "lacks agents/read"}}
        azure = (
            _healthy_azure()
            .on("GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}", 403, json_body=error,
                headers={"apim-request-id": "apim-1"})
            .on("POST", f"https://{FOUNDRY_HOST}{RESPONSES_PATH}", 403, json_body=error)
        )

        report, results = await _run(_settings(), azure)

        agent = results["foundry_agent"]
        assert report.ok is False
        assert agent.status == "failed"
        assert agent.message == "HTTP 403 (PermissionDenied)"
        assert agent.hint == HINT_FOUNDRY_RBAC
        assert agent.request_id == "apim-1"
        assert results["foundry_version"].status == "skipped"
        assert results["foundry_roundtrip"].hint == HINT_FOUNDRY_RBAC
        assert "Azure AI User" in HINT_FOUNDRY_RBAC

    @pytest.mark.parametrize(
        ("status", "code", "expected"),
        [
            (403, "AgentDisabled", "disabled"),
            (404, "NotFound", "FOUNDRY_HOSTED_AGENT_NAME"),
            (401, "Unauthorized", "AZURE_TENANT_ID"),
            (429, "TooManyRequests", "Throttled"),
        ],
    )
    async def test_agent_failures_have_distinct_hints(self, status, code, expected):
        azure = _healthy_azure().on(
            "GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}", status,
            json_body={"error": {"code": code}},
        )

        _, results = await _run(_settings(), azure)

        assert results["foundry_agent"].status == "failed"
        assert results["foundry_agent"].error_code == code
        assert expected in results["foundry_agent"].hint

    @pytest.mark.parametrize(
        ("state", "expected"),
        [("active", "ok"), ("creating", "warning"), ("failed", "failed"), ("", "skipped")],
    )
    async def test_latest_version_status_is_classified(self, state, expected):
        azure = _healthy_azure().on(
            "GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}", json_body=_agent_payload(status=state)
        )

        _, results = await _run(_settings(), azure)

        assert results["foundry_version"].status == expected

    async def test_configured_version_that_does_not_exist_fails(self):
        azure = _healthy_azure().on(
            "GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}/versions/7", 404,
            json_body={"error": {"code": "NotFound"}},
        )

        _, results = await _run(_settings(foundry_hosted_agent_version="7"), azure)

        version = results["foundry_version"]
        assert version.status == "failed"
        assert version.message == "Configured version 7 does not exist (latest is 3)."

    async def test_configured_older_version_reports_its_own_status(self):
        azure = _healthy_azure().on(
            "GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}/versions/2",
            json_body={"version": "2", "status": "active"},
        )

        _, results = await _run(_settings(foundry_hosted_agent_version="2"), azure)

        assert results["foundry_version"].status == "ok"
        assert results["foundry_version"].message == "version 2 (latest is 3) is active"

    async def test_non_hosted_agent_kind_fails(self):
        azure = _healthy_azure().on(
            "GET", f"https://{FOUNDRY_HOST}{AGENT_PATH}", json_body=_agent_payload(kind="prompt")
        )

        _, results = await _run(_settings(), azure)

        assert results["foundry_agent"].status == "failed"
        assert "expected kind 'hosted'" in results["foundry_agent"].message

    async def test_trace_marker_alone_does_not_confirm_the_hosted_contract(self):
        azure = _healthy_azure().on(
            "POST",
            f"https://{FOUNDRY_HOST}{RESPONSES_PATH}",
            json_body={
                "status": "completed",
                "output_text": json.dumps({"trace_id": "invalid-request", "error": "private"}),
            },
        )
        report, results = await _run(_settings(), azure)
        assert results["foundry_roundtrip"].status == "failed"
        assert "private" not in report.model_dump_json()

    async def test_configured_specialists_are_checked_individually(self):
        names = {
            "foundry_coordinator_agent_name": "coord",
            "foundry_resource_graph_agent_name": "rg",
            "foundry_azure_api_agent_name": "api",
            "foundry_report_writer_agent_name": "writer",
            "foundry_quality_reviewer_agent_name": "reviewer",
        }
        azure = _healthy_azure()
        for name in ("coord", "rg", "api", "writer"):
            azure.on("GET", f"{ENDPOINT}/agents/{name}", json_body={"name": name})
        azure.on("GET", f"{ENDPOINT}/agents/reviewer", 404, json_body={"error": {"code": "NotFound"}})

        _, results = await _run(_settings(**names), azure)

        specialists = results["foundry_specialists"]
        assert specialists.status == "failed"
        assert specialists.message == "Missing: quality_reviewer=reviewer"

    async def test_container_start_failure_reports_the_session(self):
        azure = _healthy_azure().on(
            "POST", f"https://{FOUNDRY_HOST}{RESPONSES_PATH}", 424,
            json_body={"error": {"code": "session_not_ready"}},
            headers={"x-agent-session-id": "sess-9"},
        )

        _, results = await _run(_settings(), azure)

        roundtrip = results["foundry_roundtrip"]
        assert roundtrip.status == "failed"
        assert roundtrip.message == "HTTP 424 (session_not_ready) · session sess-9"
        assert "container" in roundtrip.hint

    async def test_runtime_failure_inside_the_container_is_reported(self):
        azure = _healthy_azure().on(
            "POST", f"https://{FOUNDRY_HOST}{RESPONSES_PATH}",
            json_body={"status": "failed", "error": {"code": "server_error", "message": "boom"}},
        )

        _, results = await _run(_settings(), azure)

        roundtrip = results["foundry_roundtrip"]
        assert roundtrip.status == "failed"
        assert roundtrip.error_code == "server_error"
        assert "AZBRIEF_PROMPT_*" in roundtrip.hint

    async def test_unexpected_reply_text_is_not_treated_as_healthy(self):
        azure = _healthy_azure().on(
            "POST", f"https://{FOUNDRY_HOST}{RESPONSES_PATH}",
            json_body={"status": "completed", "output_text": "hello"},
        )

        _, results = await _run(_settings(), azure)

        assert results["foundry_roundtrip"].status == "failed"
        assert results["foundry_roundtrip"].message.startswith("Unexpected Hosted Agent reply")

    async def test_unconfigured_hosted_agent_fails_closed(self):
        _, results = await _run(
            _settings(foundry_project_endpoint=None, foundry_hosted_agent_name=None),
            _healthy_azure(),
        )

        assert results["foundry_agent"].status == "failed"
        assert "no local analysis fallback" in results["foundry_agent"].hint
        assert results["foundry_roundtrip"].status == "skipped"


class TestStorage:
    async def test_proxy_success_pages_do_not_confirm_blob_access(self):
        container = f"https://{BLOB_HOST}/azbrief"
        page = "<html>Sign in to proxy</html>"
        azure = (
            _healthy_azure()
            .on("HEAD", CHECKPOINT_URL, headers={"Content-Type": "text/html"})
            .on("GET", container, text=page)
            .on("PUT", f"https://{BLOB_HOST}{PROBE_PATH}", text=page)
        )

        report, results = await _run(_settings(archive_blob_container_url=container), azure)

        assert not report.ok
        for probe_id in ("storage_checkpoint", "storage_archive", "storage_write"):
            assert results[probe_id].status == "failed"
            assert results[probe_id].status_code == 200
            assert "proxy" in results[probe_id].hint
        assert page not in report.model_dump_json()

    @pytest.mark.parametrize(
        ("code", "message", "hint"),
        [
            ("AuthorizationFailure", "storage firewall", HINT_STORAGE_NETWORK),
            ("AuthorizationSourceIPMismatch", "storage firewall", HINT_STORAGE_NETWORK),
            ("AuthorizationPermissionMismatch", "Blob data role", HINT_STORAGE_RBAC),
        ],
    )
    async def test_firewall_and_rbac_denials_are_distinguished(self, code, message, hint):
        denied = {"x-ms-error-code": code}
        azure = (
            _healthy_azure()
            .on("HEAD", CHECKPOINT_URL, 403, headers=denied)
            .on("PUT", f"https://{BLOB_HOST}{PROBE_PATH}", 403, headers=denied)
        )

        report, results = await _run(_settings(), azure)

        for probe_id in ("storage_checkpoint", "storage_write"):
            assert results[probe_id].status == "failed"
            assert message in results[probe_id].message
            assert results[probe_id].hint == hint
        assert report.ok is False

    async def test_missing_container_fails_the_write_probe(self):
        missing = {"x-ms-error-code": "ContainerNotFound"}
        azure = (
            _healthy_azure()
            .on("HEAD", CHECKPOINT_URL, 404, headers=missing)
            .on("PUT", f"https://{BLOB_HOST}{PROBE_PATH}", 404, headers=missing)
        )

        _, results = await _run(_settings(), azure)

        assert results["storage_checkpoint"].status == "warning"
        assert results["storage_write"].status == "failed"
        assert results["storage_write"].error_code == "ContainerNotFound"

    async def test_archive_container_is_listed(self):
        azure = _healthy_azure().on("GET", f"https://{BLOB_HOST}/azbrief", text="<EnumerationResults/>")

        _, results = await _run(
            _settings(archive_blob_container_url=f"https://{BLOB_HOST}/azbrief"), azure
        )

        listing = azure.find("GET", "/azbrief")
        assert listing.url.params["restype"] == "container"
        assert listing.url.params["comp"] == "list"
        assert results["storage_archive"].status == "ok"

    async def test_unresolvable_host_points_to_private_dns(self):
        def unresolvable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)

        azure = (
            _healthy_azure()
            .on("HEAD", CHECKPOINT_URL, handler=unresolvable)
            .on("PUT", f"https://{BLOB_HOST}{PROBE_PATH}", handler=unresolvable)
        )

        _, results = await _run(_settings(), azure)

        assert results["storage_checkpoint"].status == "failed"
        assert results["storage_checkpoint"].message == "DNS resolution failed (ConnectError)"
        assert results["storage_checkpoint"].hint == HINT_PRIVATE_DNS

    async def test_environment_mode_probes_the_scheduler_state_blob(self):
        missing = {"x-ms-error-code": "BlobNotFound"}
        azure = _healthy_azure().on("HEAD", RUN_STATE_URL, 404, headers=missing)

        _, results = await _run(_settings(admin_configuration_source="environment"), azure)

        state = results["storage_admin_config"]
        assert state.status == "ok"
        assert state.name == "Scheduler state blob"
        assert state.target == RUN_STATE_URL
        assert "first scheduled run" in state.message
        assert not any(request.url.path.endswith("admin-config.json") for request in azure.requests)

    async def test_invalid_explicit_admin_config_url_fails_instead_of_disappearing(self):
        _, results = await _run(
            _settings(admin_config_blob_url="http://acct.blob.core.windows.net/azbrief/x.json"),
            _healthy_azure(),
        )

        assert results["storage_admin_config"].status == "failed"
        assert results["storage_admin_config"].hint == "Correct the Blob URL setting."


class TestKeyVault:

    async def test_malformed_map_does_not_hide_other_diagnostics(self):
        report, results = await _run(
            _settings(azbrief_key_vault_references='{"API_KEY": "private"'), _healthy_azure()
        )
        assert results["key_vault_metadata"].status == "failed"
        assert results["foundry_roundtrip"].status == "ok"
        assert "private" not in report.model_dump_json()

    async def test_secret_get_closes_success_stream_without_reading_it(self):
        class SecretStream(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                pytest.fail("The diagnostic must not read the secret body")
                yield b""

            async def aclose(self):
                self.closed = True

        stream = SecretStream()
        azure = _healthy_azure().on(
            "GET",
            f"https://{KV_HOST}/secrets/api-key/abc123",
            handler=lambda _: httpx.Response(
                200, headers={"Content-Type": "application/json; charset=utf-8"}, stream=stream
            ),
        )
        reference = "@Microsoft.KeyVault(VaultName=kv-azb;SecretName=api-key;SecretVersion=abc123)"
        _, results = await _run(
            _settings(azbrief_key_vault_references=json.dumps({"API_KEY": reference})), azure
        )
        assert results["key_vault_api_key"].status == "ok"
        assert stream.closed

    @pytest.mark.parametrize("status", [200, 403])
    async def test_resolved_setting_still_requires_live_secret_access(self, status):
        reference = f"@Microsoft.KeyVault(SecretUri=https://{KV_HOST}/secrets/api-key/abc123)"
        azure = _healthy_azure().on(
            "GET",
            f"https://{KV_HOST}/secrets/api-key/abc123",
            status,
            json_body=(
                {"value": "never-show-this"}
                if status == 200
                else {"error": {"code": "Forbidden", "innererror": {"code": "ForbiddenByRbac"}}}
            ),
            headers={"x-ms-request-id": "kv-request"},
        )
        settings = _settings(azbrief_key_vault_references=json.dumps({"API_KEY": reference}))
        report, results = await _run(settings, azure)

        probe = results["key_vault_api_key"]
        assert probe.status == ("ok" if status == 200 else "failed")
        assert probe.status_code == status
        assert probe.request_id == "kv-request"
        assert report.ok is (status == 200)
        assert "never-show-this" not in report.model_dump_json()
        assert "plain-api-key" not in report.model_dump_json()
        assert azure.find("GET", "/secrets/api-key/abc123").headers["Authorization"] == (
            f"Bearer {SECRET_TOKEN}"
        )

    async def test_resolved_app_service_reference_is_discovered_from_arm(self):
        site_path = (
            f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-azb/providers/Microsoft.Web"
            "/sites/app-azb/config/configreferences/appsettings"
        )
        environ = {
            "WEBSITE_SITE_NAME": "app-azb",
            "WEBSITE_RESOURCE_GROUP": "rg-azb",
            "WEBSITE_OWNER_NAME": f"{SUBSCRIPTION}+rg-azb-KoreaCentralwebspace-Linux",
        }
        azure = (
            _healthy_azure()
            .on(
                "GET",
                f"https://management.azure.com{site_path}",
                json_body={
                    "value": [
                        {
                            "id": f"{site_path}/API_KEY",
                            "properties": {
                                "vaultName": "kv-azb",
                                "secretName": "api-key",
                                "status": "Resolved",
                            },
                        }
                    ]
                },
            )
            .on(
                "GET",
                f"https://{KV_HOST}/secrets/api-key",
                404,
                json_body={"error": {"code": "SecretNotFound"}},
            )
        )
        report, results = await _run(_settings(), azure, environ=environ)
        assert not report.ok
        assert results["key_vault_api_key"].error_code == "SecretNotFound"
        assert "App Service status Resolved" in results["key_vault_api_key"].message

        azure.on("GET", f"https://management.azure.com{site_path}", 403)
        _, results = await _run(_settings(), azure, environ=environ)
        assert results["key_vault_app_service"].status == "warning"
        assert results["key_vault_app_service"].status_code == 403

    async def test_non_vault_reference_is_not_contacted(self):
        azure = _healthy_azure()
        _, results = await _run(
            _settings(api_key="@Microsoft.KeyVault(SecretUri=https://wrong.example/secrets/s)"),
            azure,
        )
        assert results["key_vault_api_key"].status == "failed"
        assert all(request.url.host != "wrong.example" for request in azure.requests)

    @pytest.mark.parametrize(
        ("status", "inner", "fragment", "hint"),
        [
            (403, "ForbiddenByRbac", "lacks secret read permission", HINT_KV_RBAC),
            (403, "ForbiddenByFirewall", "firewall rejected", HINT_KV_NETWORK),
            (200, None, "can read the secret now", HINT_KV_REFRESH),
            (404, "SecretNotFound", "does not exist", "Create the secret"),
        ],
    )
    async def test_unresolved_reference_is_explained_by_the_vault(
        self, status, inner, fragment, hint
    ):
        body: dict[str, Any] = {"value": "hidden"}
        if inner:
            body = {"error": {"code": "Forbidden", "innererror": {"code": inner}}}
        azure = _healthy_azure().on(
            "GET", f"https://{KV_HOST}/secrets/api-key", status, json_body=body
        )
        credential = FakeCredential()

        report, results = await _run(_settings(api_key=KV_REFERENCE), azure, credential)

        reference = results["key_vault_api_key"]
        assert reference.status == "failed"
        assert reference.target == f"{KV_HOST}/secrets/api-key"
        assert "API_KEY is still the literal Key Vault reference" in reference.message
        assert fragment in reference.message
        assert hint in reference.hint
        assert KEY_VAULT_SCOPE in credential.scopes
        assert report.ok is False

    async def test_app_service_reference_status_is_included_when_readable(self):
        site_path = (
            f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg-azb/providers/Microsoft.Web"
            "/sites/app-azb/config/configreferences/appsettings"
        )
        azure = (
            _healthy_azure()
            .on(
                "GET", f"https://management.azure.com{site_path}",
                json_body={
                    "value": [
                        {
                            "name": "app-azb/MAIL_LOGIC_APP_URL",
                            "properties": {
                                "status": "AccessToKeyVaultDenied",
                                "details": "Key Vault reference was not able to be resolved",
                            },
                        }
                    ]
                },
            )
            .on(
                "GET", f"https://{KV_HOST}/secrets/mail-url", 403,
                json_body={"error": {"code": "Forbidden", "innererror": {"code": "ForbiddenByRbac"}}},
            )
        )
        environ = {
            "WEBSITE_SITE_NAME": "app-azb",
            "WEBSITE_RESOURCE_GROUP": "rg-azb",
            "WEBSITE_OWNER_NAME": f"{SUBSCRIPTION}+rg-azb-KoreaCentralwebspace-Linux",
            "MAIL_LOGIC_APP_URL": f"@Microsoft.KeyVault(SecretUri=https://{KV_HOST}/secrets/mail-url)",
        }

        _, results = await _run(_settings(), azure, environ=environ)

        reference = results["key_vault_mail_logic_app_url"]
        assert "App Service status AccessToKeyVaultDenied" in reference.message
        assert reference.hint == HINT_KV_RBAC
        assert "key_vault_app_service" not in results

    async def test_unparseable_reference_fails_with_syntax_hint(self):
        _, results = await _run(
            _settings(api_key="@Microsoft.KeyVault(SecretUri=not-a-url)"), _healthy_azure()
        )

        assert results["key_vault_api_key"].status == "failed"
        assert "could not be parsed" in results["key_vault_api_key"].message


class TestMail:
    @pytest.mark.parametrize(
        ("status", "expected", "fragment"),
        [
            (400, "failed", "HTTP 400"),
            (202, "warning", "without recipients"),
            (401, "failed", "HTTP 401"),
            (404, "failed", "HTTP 404"),
        ],
    )
    async def test_logic_app_probe_is_classified_without_sending_mail(
        self, status, expected, fragment
    ):
        azure = _healthy_azure().on("POST", LOGIC_APP_URL, status, json_body={"error": {"code": "x"}})

        report, results = await _run(
            _settings(mail_enabled=True, mail_logic_app_url=LOGIC_APP_URL), azure
        )

        relay = results["mail_logic_app"]
        assert relay.status == expected
        assert fragment in relay.message
        assert relay.target == LOGIC_APP_HOST
        assert results["mail_delivery"].status == "skipped"
        payload = json.loads(azure.find("POST", urlsplit(LOGIC_APP_URL).path).content)
        assert "recipients" not in payload
        assert "content" not in payload
        dumped = report.model_dump_json()
        assert "SECRETSIG" not in dumped
        assert "sig=" not in dumped
        assert "/api/send-mail" not in dumped

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ({"error": {"code": "TriggerInputSchemaMismatch"}}, "ok"),
            ({"status": "rejected", "reason": "secret text", "runId": "relay-123"}, "failed"),
            ({"error": {"code": "BadRequest", "message": "secret text"}}, "failed"),
        ],
    )
    async def test_only_trigger_schema_errors_confirm_reachability(self, body, expected):
        azure = _healthy_azure().on("POST", LOGIC_APP_URL, 400, json_body=body)
        report, results = await _run(
            _settings(
                mail_enabled=True,
                mail_logic_app_url=LOGIC_APP_URL,
                email_recipient_address="operator@example.org",
            ),
            azure,
        )
        trigger = results["mail_logic_app"]
        assert trigger.status == expected
        if body.get("status") == "rejected":
            assert "MAIL_ALLOWED_CALLERS" in trigger.hint
            assert trigger.request_id == "relay-123"
        assert results["mail_delivery"].status == "skipped"
        assert "secret text" not in report.model_dump_json()
        assert "operator@example.org" not in report.model_dump_json()
        assert len([r for r in azure.requests if r.url.host == LOGIC_APP_HOST]) == 1

    @pytest.mark.parametrize(
        ("status", "state", "expected"),
        [
            (202, "accepted", "ok"),
            (202, "", "warning"),
            (400, "rejected", "failed"),
            (502, "failed", "failed"),
        ],
    )
    async def test_real_send_is_opt_in_and_separate_from_trigger(self, status, state, expected):
        def relay(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            if "recipients" not in body:
                return httpx.Response(400, json={"error": {"code": "TriggerInputSchemaMismatch"}})
            assert request.headers["x-caller-app"] == body["callerApp"] == "azbrief"
            assert request.headers["x-azbrief-message-id"] == body["messageId"]
            assert request.headers["Authorization"] == f"Bearer {SECRET_TOKEN}"
            assert body["recipients"] == {"to": [{"address": "operator@example.org"}]}
            assert body["content"]["subject"] and body["content"]["plainText"]
            assert "senderAddress" not in body
            return httpx.Response(
                status,
                json={
                    "status": state,
                    "messageId": body["messageId"],
                    "backend": "office365",
                    "runId": "run-42",
                    "connectorStatusCode": 403,
                    "reason": "private explanation",
                },
            )

        azure = _healthy_azure().on("POST", LOGIC_APP_URL, handler=relay)
        report, results = await _run(
            _settings(
                mail_enabled=True,
                mail_logic_app_url=LOGIC_APP_URL,
                mail_logic_app_audience="api://relay",
                email_recipient_address="operator@example.org",
            ),
            azure,
            send_test_email=True,
        )
        assert len([r for r in azure.requests if r.url.host == LOGIC_APP_HOST]) == 2
        assert results["mail_logic_app"].status == "ok"
        delivery = results["mail_delivery"]
        assert delivery.status == expected
        assert delivery.status_code == status
        assert delivery.request_id == "run-42"
        if status == 502:
            assert "403" in delivery.message
        if status == 400:
            assert "MAIL_DEFAULT_SENDER" in delivery.hint
        for sensitive in ("SECRETSIG", "operator@example.org", "private explanation", SECRET_TOKEN):
            assert sensitive not in report.model_dump_json()

    @pytest.mark.parametrize("recipient", [None, "a@co.com;b@co.com", "invalid", "a@host"])
    async def test_no_test_submission_without_one_configured_recipient(self, recipient):
        azure = _healthy_azure().on(
            "POST", LOGIC_APP_URL, 400, json_body={"error": {"code": "TriggerInputSchemaMismatch"}}
        )
        _, results = await _run(
            _settings(
                mail_enabled=True,
                mail_logic_app_url=LOGIC_APP_URL,
                email_recipient_address=recipient,
            ),
            azure,
            send_test_email=True,
        )
        assert results["mail_delivery"].status == "failed"
        assert "EMAIL_RECIPIENT_ADDRESS" in results["mail_delivery"].hint
        assert len([r for r in azure.requests if r.url.host == LOGIC_APP_HOST]) == 1

    async def test_invalid_callback_does_not_abort_other_checks(self):
        report, results = await _run(
            _settings(mail_enabled=True, mail_logic_app_url="https://[bad?sig=PRIVATE"),
            _healthy_azure(),
        )
        assert results["mail_logic_app"].status == "failed"
        assert results["storage_write"].status == "ok"
        assert "PRIVATE" not in report.model_dump_json()

    async def test_rejected_trigger_stops_even_an_explicit_test(self):
        azure = _healthy_azure().on("POST", LOGIC_APP_URL, 400, json_body={"status": "rejected"})
        _, results = await _run(
            _settings(
                mail_enabled=True,
                mail_logic_app_url=LOGIC_APP_URL,
                email_recipient_address="operator@example.org",
            ),
            azure,
            send_test_email=True,
        )
        assert results["mail_logic_app"].status == "failed"
        assert results["mail_delivery"].status == "skipped"
        assert len([r for r in azure.requests if r.url.host == LOGIC_APP_HOST]) == 1

    async def test_invalid_signature_hint_names_the_sig(self):
        azure = _healthy_azure().on("POST", LOGIC_APP_URL, 401, json_body={})

        _, results = await _run(
            _settings(mail_enabled=True, mail_logic_app_url=LOGIC_APP_URL), azure
        )

        assert "(sig)" in results["mail_logic_app"].hint

    async def test_unresolved_logic_app_reference_is_not_called(self):
        reference = f"@Microsoft.KeyVault(SecretUri=https://{KV_HOST}/secrets/mail-url)"
        azure = _healthy_azure().on(
            "GET", f"https://{KV_HOST}/secrets/mail-url", 403,
            json_body={"error": {"code": "Forbidden"}},
        )

        _, results = await _run(
            _settings(mail_enabled=True, mail_logic_app_url=reference), azure
        )

        assert results["mail_logic_app"].status == "failed"
        assert "unresolved Key Vault reference" in results["mail_logic_app"].message
        assert results["key_vault_mail_logic_app_url"].status == "failed"

    @pytest.mark.parametrize(
        ("roles", "expected"), [(["Mail.Send"], "ok"), (["User.Read.All"], "failed")]
    )
    async def test_graph_mail_send_role_is_read_from_the_token(self, roles, expected):
        credential = FakeCredential(tokens={GRAPH_SCOPE: _jwt({"roles": roles})})

        _, results = await _run(
            _settings(mail_enabled=True, email_sender_address="noreply@co.com"),
            _healthy_azure(),
            credential,
        )

        assert results["mail_graph"].status == expected
        assert results["identity_graph"].status == "ok"

    async def test_enabled_mail_without_transport_fails(self):
        _, results = await _run(_settings(mail_enabled=True), _healthy_azure())

        assert results["mail_transport"].status == "failed"


class TestIdentityAndRunner:
    async def test_credential_creation_failure_skips_dependent_probes(self):
        def broken() -> FakeCredential:
            raise ValueError("AZURE_CLIENT_ID is not a valid GUID")

        report, results = await _run(_settings(), _healthy_azure(), broken)

        assert results["identity_credential"].status == "failed"
        assert "AZURE_CLIENT_ID" in results["identity_credential"].hint
        assert results["foundry_agent"].status == "skipped"
        assert results["foundry_roundtrip"].status == "skipped"
        assert results["storage_checkpoint"].status == "skipped"
        assert results["storage_write"].status == "skipped"
        assert report.ok is False

    async def test_one_failed_audience_only_skips_its_own_probes(self):
        credential = FakeCredential(fail=("https://storage.azure.com/.default",))

        _, results = await _run(_settings(), _healthy_azure(), credential)

        token = results["identity_storage"]
        assert token.status == "failed"
        assert "https://login" not in token.message
        assert "client_secret" not in token.message
        assert results["storage_write"].status == "skipped"
        assert results["foundry_agent"].status == "ok"

    async def test_slow_dependency_times_out_with_a_clear_message(self):
        async def stalled(_request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(5)
            return httpx.Response(200)

        azure = FakeAzure().on("GET", f"https://{RSS_HOST}{RSS_PATH}", handler=stalled)
        settings = _settings(
            foundry_project_endpoint=None,
            foundry_hosted_agent_name=None,
            checkpoint_blob_url=None,
        )

        _, results = await _run(settings, azure, probe_timeout_s=0.2)

        assert results["network_rss"].status == "failed"
        assert results["network_rss"].message == "No answer within 0.2s"
        assert results["identity_tokens"].status == "skipped"

    async def test_blocked_internet_egress_is_reported(self):
        azure = _healthy_azure().on("GET", f"https://{RSS_HOST}{RSS_PATH}", 403, text="denied")

        _, results = await _run(_settings(), azure)

        assert results["network_rss"].status == "failed"
        assert "NAT gateway" in results["network_rss"].hint

    async def test_successful_proxy_page_is_not_a_working_rss_feed(self):
        azure = _healthy_azure().on("GET", f"https://{RSS_HOST}{RSS_PATH}", text="<html/>")
        _, results = await _run(_settings(), azure)
        assert results["network_rss"].status == "warning"
        assert results["network_rss"].status_code == 200

    async def test_report_never_contains_tokens_or_secret_values(self):
        credential = FakeCredential(tokens={GRAPH_SCOPE: _jwt({"roles": []})})
        azure = _healthy_azure().on(
            "GET", f"https://{KV_HOST}/secrets/api-key", 403,
            json_body={"error": {"code": "Forbidden"}},
        )

        report, _ = await _run(
            _settings(api_key=KV_REFERENCE, mail_enabled=True, email_sender_address="n@co.com"),
            azure,
            credential,
        )

        dumped = report.model_dump_json()
        assert SECRET_TOKEN not in dumped
        assert "Bearer" not in dumped
        assert "plain-api-key" not in dumped

    async def test_runs_are_serialized_per_process(self):
        observed: list[bool] = []

        def factory() -> FakeCredential:
            observed.append(diagnostics_running())
            return FakeCredential()

        await run_admin_diagnostics(
            _settings(),
            credential_factory=factory,
            transport=httpx.MockTransport(_healthy_azure()),
            environ={},
        )

        assert observed == [True]
        assert diagnostics_running() is False


class TestDiagnosticsRoute:
    _ENV = (
        "ADMIN_UI_ENABLED",
        "ADMIN_REQUIRE_AUTH",
        "ADMIN_ALLOWED_PRINCIPALS",
    )

    @pytest.fixture(autouse=True)
    def _isolated(self, monkeypatch):
        for key in self._ENV:
            monkeypatch.delenv(key, raising=False)
        get_settings.cache_clear()
        yield
        get_settings.cache_clear()

    @pytest.fixture
    def client(self):
        from src.main import app

        return TestClient(app)

    @staticmethod
    def _configure(monkeypatch, **env: str) -> None:
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()

    def test_route_is_hidden_while_admin_is_disabled(self, client, monkeypatch):
        self._configure(monkeypatch, ADMIN_UI_ENABLED="false")
        assert client.post("/api/admin/diagnostics").status_code == 404

    def test_route_requires_an_administrator(self, client, monkeypatch):
        self._configure(
            monkeypatch,
            ADMIN_UI_ENABLED="true",
            ADMIN_REQUIRE_AUTH="true",
            ADMIN_ALLOWED_PRINCIPALS="admin@co.com",
        )
        assert client.post("/api/admin/diagnostics").status_code == 401

    def test_concurrent_run_is_rejected(self, client, monkeypatch):
        self._configure(monkeypatch, ADMIN_UI_ENABLED="true", ADMIN_REQUIRE_AUTH="false")
        monkeypatch.setattr("src.admin.router.diagnostics_running", lambda: True)

        response = client.post("/api/admin/diagnostics")

        assert response.status_code == 409
        assert response.json()["detail"] == "Diagnostics are already running."

    @pytest.mark.parametrize(
        "body", [None, {}, {"send_test_email": False}, {"send_test_email": True}]
    )
    def test_report_is_returned_as_json(self, client, monkeypatch, body):
        from datetime import datetime, timezone

        from src.admin.diagnostics import DiagnosticGroup

        self._configure(monkeypatch, ADMIN_UI_ENABLED="true", ADMIN_REQUIRE_AUTH="false")

        async def fake_run(*, send_test_email: bool) -> DiagnosticsReport:
            assert send_test_email is bool(body and body["send_test_email"])
            result = DiagnosticResult(
                id="foundry_agent",
                group="foundry",
                name="Hosted Agent definition",
                status="failed",
                message="HTTP 403 (PermissionDenied)",
                hint=HINT_FOUNDRY_RBAC,
                status_code=403,
            )
            return DiagnosticsReport(
                ok=False,
                checked_at=datetime.now(timezone.utc),
                duration_ms=12,
                counts={"ok": 0, "warning": 0, "failed": 1, "skipped": 0},
                groups=[
                    DiagnosticGroup(
                        id="foundry", title="Microsoft Foundry", status="failed",
                        results=[result],
                    )
                ],
            )

        monkeypatch.setattr("src.admin.router.diagnostics_running", lambda: False)
        monkeypatch.setattr("src.admin.router.run_admin_diagnostics", fake_run)

        response = client.post("/api/admin/diagnostics", json=body)

        assert response.status_code == 200
        report = response.json()
        assert report["ok"] is False
        assert report["groups"][0]["results"][0]["hint"] == HINT_FOUNDRY_RBAC

    @pytest.mark.parametrize(
        ("body", "headers", "expected"),
        [
            ({"send_test_email": "true"}, {}, 422),
            ({"send_test_email": 1}, {}, 422),
            ({"send_test_email": True, "recipient": "other@example.org"}, {}, 422),
            ({"send_test_email": True}, {"Origin": "https://other.example.org"}, 403),
        ],
    )
    def test_rejects_unsafe_submission_options(self, client, monkeypatch, body, headers, expected):
        self._configure(monkeypatch, ADMIN_UI_ENABLED="true", ADMIN_REQUIRE_AUTH="false")
        monkeypatch.setattr(
            "src.admin.router.run_admin_diagnostics", lambda **_: pytest.fail("unexpected probe")
        )
        response = client.post("/api/admin/diagnostics", json=body, headers=headers)
        assert response.status_code == expected

    def test_page_exposes_the_diagnostics_command(self):
        from src.admin.page import render_admin_page

        html = render_admin_page(nonce="n", profile="enterprise", user="admin")

        assert 'id="status-diagnose"' in html
        assert 'id="diagnostics-results"' in html
        assert "/api/admin/diagnostics" in html
        assert "innerHTML" not in html
