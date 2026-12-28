"""Tests for KT built-in password auth (admin/password), dedicated Key Vault guards, UAMI, and lazy Blob creation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from src.archive.models import ArchiveQuery
from src.config import get_azure_credential, get_settings
from src.main import app
from src.services import blob_client as blob_module
from src.services.archive import BlobArchiveStore
from src.services.blob_client import BlobHttpClient
from src.ui.auth import (
    hash_password_pbkdf2,
    hash_password_scrypt,
    password_session_manager,
    verify_password_hash,
    verify_password_scrypt,
)

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_CONFIG_EXAMPLE = ROOT / "infra" / "appservice" / "deploy.config.example.json"


@pytest.fixture(autouse=True)
def _clean_auth_state(monkeypatch):
    for key in (
        "AUTH_PROVIDER",
        "ADMIN_UI_ENABLED",
        "ARCHIVE_UI_ENABLED",
        "ADMIN_USERNAME",
        "ADMIN_PASSWORD",
        "ADMIN_PASSWORD_HASH",
        "API_KEY",
        "WEBSITE_SITE_NAME",
        "AZURE_CLIENT_ID",
        "AZBRIEF_MANAGED_IDENTITY_CLIENT_ID",
    ):
        monkeypatch.delenv(key, raising=False)
    password_session_manager.clear()
    get_settings.cache_clear()
    yield
    password_session_manager.clear()
    get_settings.cache_clear()


class TestKtDefaultAdminCredentials:
    def test_deploy_config_example_verifies_kt_initial_admin_password_and_dedicated_keyvault_policy(
        self,
    ):
        cfg = json.loads(DEPLOY_CONFIG_EXAMPLE.read_text(encoding="utf-8"))
        assert cfg["resourceGroup"] == "rg-az01-og084902-stg-cloudwiz-msp-azbrief-01"
        assert cfg["subscriptionId"] == "85917d52-02ad-493b-a2f7-d6180b0750aa"
        assert cfg["managedIdentityName"] == "umi-az01-stg-cloudwiz-msp-azbrief-01"
        assert cfg["keyVault"] == ""
        assert "kv-az01-stg-cloudwiz-msp" not in cfg["keyVault"]
        assert cfg["authProvider"] == "password"
        assert cfg["adminUsername"] == "admin"
        assert verify_password_hash("password", cfg["adminPasswordHash"]) is True
        assert verify_password_hash("ktcloud!ab", cfg["adminPasswordHash"]) is False
        assert verify_password_hash("wrong-password", cfg["adminPasswordHash"]) is False

    def test_both_pbkdf2_and_scrypt_verifiers_work(self):
        pbkdf2_ver = hash_password_pbkdf2("password")
        scrypt_ver = hash_password_scrypt("password")
        assert verify_password_hash("password", pbkdf2_ver) is True
        assert verify_password_hash("password", scrypt_ver) is True
        assert verify_password_scrypt("password", scrypt_ver) is True
        assert verify_password_hash("wrong", pbkdf2_ver) is False
        assert verify_password_hash("wrong", scrypt_ver) is False

    def test_password_login_session_cookie_csrf_and_logout_flow(self, monkeypatch):
        cfg = json.loads(DEPLOY_CONFIG_EXAMPLE.read_text(encoding="utf-8"))
        monkeypatch.setenv("AZURE_TENANT_ID", "e6c9ec09-8430-4a99-bf15-242bc089b409")
        monkeypatch.setenv("AUTH_PROVIDER", "password")
        monkeypatch.setenv("ADMIN_UI_ENABLED", "true")
        monkeypatch.setenv("ARCHIVE_UI_ENABLED", "true")
        monkeypatch.setenv("ADMIN_USERNAME", cfg["adminUsername"])
        monkeypatch.setenv("ADMIN_PASSWORD_HASH", cfg["adminPasswordHash"])
        get_settings.cache_clear()

        client = TestClient(app)

        # Unauthenticated browser hits /admin -> redirected to /login?next=/admin
        unauth = client.get("/admin", follow_redirects=False)
        assert unauth.status_code == 302
        assert unauth.headers["location"] == "/login?next=/admin"

        # Login page renders with strict CSP nonce
        login_page = client.get("/login?next=/admin")
        assert login_page.status_code == 200
        assert "Content-Security-Policy" in login_page.headers
        assert "관리자 로그인" in login_page.text

        # Wrong password rejected with 401
        bad = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "wrong", "next": "/admin"},
        )
        assert bad.status_code == 401

        # Correct KT initial credentials (admin / password) succeed and issue HttpOnly cookie
        ok = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "password", "next": "/admin"},
        )
        assert ok.status_code == 200
        assert ok.json()["redirect_to"] == "/admin"

        # Authenticated session reaches /admin and /archive
        admin_res = client.get("/admin", follow_redirects=False)
        assert admin_res.status_code == 200
        archive_res = client.get("/archive", follow_redirects=False)
        assert archive_res.status_code == 200

        # Cross-origin POST is blocked (403)
        csrf = client.post(
            "/api/auth/logout",
            headers={"Origin": "https://evil.example.com"},
        )
        assert csrf.status_code == 403

        # Legitimate logout revokes session immediately
        out = client.post("/api/auth/logout")
        assert out.status_code == 200
        after_out = client.get("/api/admin/status")
        assert after_out.status_code == 401

    def test_unresolved_keyvault_reference_fails_closed_with_503(self, monkeypatch):
        monkeypatch.setenv("AZURE_TENANT_ID", "e6c9ec09-8430-4a99-bf15-242bc089b409")
        monkeypatch.setenv("AUTH_PROVIDER", "password")
        monkeypatch.setenv("ADMIN_UI_ENABLED", "true")
        monkeypatch.setenv("ADMIN_USERNAME", "admin")
        unres = "@Microsoft.KeyVault(SecretUri=https://kv-az01-stg-cloudwiz-msp.vault.azure.net/secrets/pw)"
        monkeypatch.setenv("ADMIN_PASSWORD", unres)
        monkeypatch.setenv("API_KEY", unres)
        get_settings.cache_clear()

        client = TestClient(app)

        # Literal @Microsoft.KeyVault(...) string must NEVER authenticate
        res = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": unres},
        )
        assert res.status_code == 503

        # Pre-RBAC health endpoints still return HTTP 200
        assert client.get("/health").status_code == 200
        assert client.get("/api/health").status_code == 200

        # API key endpoint also fails closed with 503 when unresolved
        api_res = client.post(
            "/api/analyze",
            headers={"X-API-Key": unres},
            json={"update_url": "https://azure.microsoft.com/updates/1"},
        )
        assert api_res.status_code == 503

    def test_brute_force_lockout_throttles_after_five_failures(self, monkeypatch):
        monkeypatch.setenv("AZURE_TENANT_ID", "e6c9ec09-8430-4a99-bf15-242bc089b409")
        monkeypatch.setenv("AUTH_PROVIDER", "password")
        monkeypatch.setenv("ADMIN_UI_ENABLED", "true")
        monkeypatch.setenv("ADMIN_USERNAME", "admin")
        monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password_scrypt("StrongPass!1"))
        get_settings.cache_clear()

        client = TestClient(app)
        for _ in range(5):
            r = client.post("/api/auth/login", json={"username": "admin", "password": "bad"})
            assert r.status_code == 401
        locked = client.post(
            "/api/auth/login", json={"username": "admin", "password": "StrongPass!1"}
        )
        assert locked.status_code == 429
        assert "Retry-After" in locked.headers


class TestAppServiceUamiAndLazyBlobProvisioning:
    def test_appservice_requires_explicit_uami_client_id(self, monkeypatch):
        monkeypatch.setenv("AZURE_TENANT_ID", "e6c9ec09-8430-4a99-bf15-242bc089b409")
        monkeypatch.setenv("WEBSITE_SITE_NAME", "app-az01-stg-cloudwiz-msp-azbrief-01")
        get_settings.cache_clear()

        with pytest.raises(RuntimeError, match="AZURE_CLIENT_ID"):
            get_azure_credential()

        monkeypatch.setenv(
            "AZBRIEF_MANAGED_IDENTITY_CLIENT_ID", "11111111-2222-3333-4444-555555555555"
        )
        get_settings.cache_clear()
        cred = get_azure_credential()
        assert cred.__class__.__name__ == "ManagedIdentityCredential"

    @pytest.mark.asyncio
    async def test_blob_put_lazily_creates_missing_container_and_never_caches_403(
        self, monkeypatch
    ):
        calls: list[tuple[str, str]] = []
        state = {"container_created": False, "allow_rbac": False}
        real_async_client = httpx.AsyncClient

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, str(request.url)))
            if request.url.params.get("restype") == "container" and request.method == "PUT":
                if not state["allow_rbac"]:
                    return httpx.Response(403)
                state["container_created"] = True
                return httpx.Response(201)
            if request.method == "PUT":
                if not state["container_created"]:
                    return httpx.Response(
                        404,
                        headers={"x-ms-error-code": "ContainerNotFound"},
                        content=b"<Error><Code>ContainerNotFound</Code></Error>",
                    )
                return httpx.Response(201, headers={"ETag": '"v1"'})
            return httpx.Response(404)

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(blob_module.httpx, "AsyncClient", client_factory)
        cred = MagicMock()
        cred.get_token.return_value = MagicMock(token="storage-tok")
        blob = BlobHttpClient(credential_factory=lambda: cred)
        blob_url = "https://staz01stgcloudwizmsp01.blob.core.windows.net/azbrief-artifacts/state/checkpoint.json"

        # Before RBAC: container creation gets 403 -> NOT cached as ready
        first = await blob.put_block_blob(blob_url, b"{}")
        assert first.status_code == 404
        assert (
            "https://staz01stgcloudwizmsp01.blob.core.windows.net/azbrief-artifacts"
            not in blob._ready_containers
        )

        # After RBAC propagates: lazy container creation succeeds (201) and PUT retries automatically
        state["allow_rbac"] = True
        second = await blob.put_block_blob(blob_url, b"{}")
        assert second.status_code == 201
        assert (
            "https://staz01stgcloudwizmsp01.blob.core.windows.net/azbrief-artifacts"
            in blob._ready_containers
        )

    @pytest.mark.asyncio
    async def test_archive_list_returns_empty_page_when_container_not_yet_created(
        self, monkeypatch
    ):
        real_async_client = httpx.AsyncClient

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                return httpx.Response(
                    404,
                    headers={"x-ms-error-code": "ContainerNotFound"},
                    content=b"<Error><Code>ContainerNotFound</Code></Error>",
                )
            return httpx.Response(201)

        def client_factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(blob_module.httpx, "AsyncClient", client_factory)
        store = BlobArchiveStore(
            "https://staz01stgcloudwizmsp01.blob.core.windows.net/azbrief-artifacts"
        )
        cred = MagicMock()
        cred.get_token.return_value = MagicMock(token="storage-tok")
        store._blob = BlobHttpClient(credential_factory=lambda: cred)

        page = await store.list(ArchiveQuery())
        assert page.items == []
        assert page.has_more is False
