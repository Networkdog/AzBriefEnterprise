"""Archive documents, access control, the article page, and lookups in large impact groups."""

import base64
import csv
import io
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from src.archive.auth import require_archive_reader
from src.archive.models import (
    ArchiveDocument,
    ArchivePage,
    ArchiveQuery,
    ArchiveSource,
    ArchiveSummary,
    parse_archive_document,
)
from src.archive.page import render_archive_page
from src.config import get_settings

UTC = timezone.utc
ARCHIVE_ID = "8211694095999-0123456789abcdef0123456789abcdef"

LEGACY = {
    "schema_version": "1",
    "archive_id": ARCHIVE_ID,
    "analyzed_at": "2026-08-30T12:00:00Z",
    "source": "scheduled_digest",
    "run_id": "run-1",
    "hosted_agent_name": "azbrief-analysis-hosted",
    "hosted_contract_version": "3",
    "trace_id": "trace-1",
    "report_language": "ko",
    "update": {
        "id": "570120",
        "title": "Retirement: TLS 1.0",
        "description": "Text",
        "link": "https://azure.microsoft.com/updates?id=570120",
        "published_date": "2026-08-29T00:00:00Z",
        "categories": ["Storage"],
        "azure_services": ["Azure Storage"],
        "learn_more_links": [{"text": "TLS", "url": "https://learn.microsoft.com/tls"}],
    },
    "result": {
        "update_id": "570120",
        "update_title": "Retirement: TLS 1.0",
        "update_category": "retirement",
        "relevance": "relevant",
        "urgency": "critical",
        "one_line_summary": "TLS 1.0 연결이 거부됩니다.",
        "relevance_reason": "1. **TLS**는 연결을 암호화합니다.\n\n1. 오래된 클라이언트가 실패합니다.",
        "relevance_evidence": "storder1이 TLS 1.0을 허용합니다.",
        "impact_summary": '{"cost_impact": "", "security_impact": "취약한 연결이 사라집니다."}',
        "impact_details": None,
        "affected_resources": [
            {
                "name": "storder1",
                "type": "Microsoft.Storage/storageAccounts",
                "resourceGroup": "rg",
                "subscriptionId": "sub-1",
                "subscriptionName": "prod-order",
                "reason": "TLS 1.0 허용",
            },
            {
                "name": "stshop1",
                "type": "Microsoft.Storage/storageAccounts",
                "resourceGroup": "rg",
                "subscriptionId": "sub-2",
                "subscriptionName": "prod-shop",
                "reason": "TLS 1.0 허용",
            },
            {
                "name": "stlog1",
                "type": "Microsoft.Storage/storageAccounts",
                "resourceGroup": "rg",
                "subscriptionId": "sub-2",
                "subscriptionName": "prod-shop",
                "reason": "설정 미확인",
            },
        ],
        "action_items": [
            {
                "step": 1,
                "task": "버전을 올립니다.",
                "deadline": "2027-02-01",
                "target_resources": ["storder1"],
                "procedure": "포털에서 바꿉니다.",
                "cli_command": "",
                "verification_status": "blocked",
            }
        ],
        "reference_docs": [
            {"title": "TLS", "url": "https://learn.microsoft.com/tls", "description": "설정 방법"}
        ],
        "additional_checks": ["클라이언트 버전을 확인하세요."],
        "should_notify": True,
    },
}


def _configure(monkeypatch, **values: str) -> None:
    defaults = {
        "AZURE_TENANT_ID": "00000000-0000-0000-0000-000000000000",
        "ARCHIVE_UI_ENABLED": "true",
        "ARCHIVE_REQUIRE_AUTH": "true",
        "ARCHIVE_ALLOWED_PRINCIPALS": "",
        "ADMIN_ALLOWED_PRINCIPALS": "",
        "AUTH_PROVIDER": "entra",
    }
    for name, value in {**defaults, **values}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def _request(**headers: str) -> Request:
    encoded = [(k.lower().replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/archive", "headers": encoded})


def _principal_blob(claims: list[dict[str, str]]) -> str:
    return base64.b64encode(json.dumps({"claims": claims}).encode()).decode()


@pytest.fixture
def document(factory) -> ArchiveDocument:
    """Report with one large group over two subscriptions."""
    resources = [
        factory.resource(f"st{subscription[-5:]}{number:03d}", subscription)
        for subscription in ("prod-order", "prod-shop")
        for number in range(30)
    ]
    resources[0] = resources[0].model_copy(update={"name": "=cmd|' /C calc'!A0"})
    report = factory.report(
        headline="<script>alert(1)</script> 제목",
        impact_groups=[
            factory.group(resources, resource_count=9_000, complete=False),
            factory.group([factory.resource("stone")], "G2"),
        ],
    )
    return ArchiveDocument(
        archive_id=ARCHIVE_ID,
        analyzed_at=datetime(2026, 12, 24, 12),
        source=ArchiveSource.SCHEDULED_DIGEST,
        run_id="run-1",
        update=factory.update().to_dict(),
        report=report,
    )


class TestDocuments:
    def test_a_document_round_trips_and_rejects_a_foreign_report(self, document):
        payload = document.model_dump_json()
        assert parse_archive_document(payload) == document
        assert document.analyzed_at.tzinfo is not None
        assert document.schema_version == "2"

        broken = json.loads(payload)
        broken["report"]["update_id"] = "different"
        with pytest.raises(ValidationError, match="report.update_id must match update.id"):
            parse_archive_document(json.dumps(broken))
        with pytest.raises(ValueError):
            parse_archive_document('{"schema_version": "9"}')

    def test_a_former_document_is_shown_in_the_current_layout(self):
        report = parse_archive_document(json.dumps(LEGACY)).report

        assert (report.headline, report.importance) == ("Retirement: TLS 1.0", "high")
        assert report.body == (
            "**TLS**는 연결을 암호화합니다.\n\n오래된 클라이언트가 실패합니다.\n\n"
            "취약한 연결이 사라집니다."
        )
        assert [
            (g.label, g.resource_count, g.subscription_count) for g in report.impact_groups
        ] == [
            ("TLS 1.0 허용", 2, 2),
            ("설정 미확인", 1, 1),
        ]
        assert report.impact_groups[0].resources[0].display_name == "prod-order / storder1"
        assert report.actions[0].steps == ["포털에서 바꿉니다."]
        assert report.actions[0].command_withheld
        assert report.references[0].note == "설정 방법"

    def test_the_list_projection_counts_resources_and_holds_nothing_personal(self, document):
        summary = ArchiveSummary.from_document(document).model_dump(mode="json")
        assert summary["affected_resource_count"] == 9_001
        assert summary["action_item_count"] == 1
        text = document.model_dump_json() + json.dumps(summary)
        for name in ("job_relevance", "role_fit", "subscriber", "recipient", "email"):
            assert f'"{name}' not in text


class TestAuthorization:
    @pytest.mark.asyncio
    async def test_disabled_archive_is_hidden(self, monkeypatch):
        _configure(monkeypatch, ARCHIVE_UI_ENABLED="false")
        with pytest.raises(HTTPException) as exc:
            await require_archive_reader(_request())
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_empty_reader_lists_deny_authenticated_users(self, monkeypatch):
        _configure(monkeypatch)
        with pytest.raises(HTTPException) as exc:
            await require_archive_reader(_request(X_MS_CLIENT_PRINCIPAL_NAME="reader@co.com"))
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_group_and_admin_are_archive_readers(self, monkeypatch):
        _configure(
            monkeypatch,
            ARCHIVE_ALLOWED_PRINCIPALS="group-a",
            ADMIN_ALLOWED_PRINCIPALS="admin@co.com",
        )
        blob = _principal_blob([{"typ": "groups", "val": "group-a"}, {"typ": "oid", "val": "u1"}])
        reader = await require_archive_reader(_request(X_MS_CLIENT_PRINCIPAL=blob))
        admin = await require_archive_reader(_request(X_MS_CLIENT_PRINCIPAL_NAME="ADMIN@co.com"))
        assert reader.id == "u1"
        assert admin.name == "ADMIN@co.com"

    @pytest.mark.asyncio
    async def test_managed_admin_is_an_archive_reader(self, monkeypatch):
        class Configuration:
            async def get_managed_admin_principals(self):
                return {"managed-admin"}

        _configure(monkeypatch)
        monkeypatch.setattr("src.archive.auth.get_admin_configuration", lambda: Configuration())
        principal = await require_archive_reader(_request(X_MS_CLIENT_PRINCIPAL_ID="managed-admin"))
        assert principal.id == "managed-admin"


class TestListPage:
    def test_identity_is_escaped_and_nothing_is_loaded_from_outside(self):
        page = render_archive_page("N0NCE", "Azure", "<img src=x onerror=alert(1)>", "ko")
        assert '<html lang="ko">' in page and "업데이트 아카이브" in page
        assert '<style nonce="N0NCE">' in page and '<script nonce="N0NCE">' in page
        assert "<img src=x" not in page and "&lt;img src=x" in page
        assert "innerHTML" not in page
        assert not re.findall(r"https?://", page)
        assert "__" not in re.sub(r"[a-z]__[a-z]", "", page)

    def test_admin_navigation_is_rendered_only_when_enabled(self):
        link = '<a class="nav-link" href="/admin">Admin</a>'
        assert link not in render_archive_page("n", "Azure", "reader")
        assert link in render_archive_page("n", "Azure", "reader", admin_enabled=True)


class TestRoutes:
    @pytest.fixture
    def client(self, monkeypatch, document):
        """Browser of an open archive that holds one document."""
        from src.main import app

        class Service:
            async def list(self, query: ArchiveQuery):
                return ArchivePage(items=[ArchiveSummary.from_document(document)], scanned=1)

            async def get(self, archive_id: str):
                return document if archive_id == document.archive_id else None

        monkeypatch.setattr("src.archive.router.get_archive_service", lambda: Service())
        _configure(monkeypatch, ARCHIVE_REQUIRE_AUTH="false")
        return TestClient(app)

    @pytest.mark.parametrize("path", ["/archive", f"/archive/{ARCHIVE_ID}"])
    def test_an_anonymous_browser_is_sent_to_sign_in_and_back(self, client, monkeypatch, path):
        _configure(monkeypatch)
        response = client.get(path, params={"q": "Storage"}, follow_redirects=False)
        assert response.status_code == 302
        query = parse_qs(urlsplit(response.headers["location"]).query)
        assert query["post_login_redirect_uri"] == [f"{path}?q=Storage"]
        assert client.get(f"/api/archive/analyses/{ARCHIVE_ID}").status_code == 401

    def test_the_article_is_rendered_on_the_server(self, client):
        response = client.get(f"/archive/{ARCHIVE_ID}", params={"q": "Storage"})

        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        policy = response.headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in policy and "'unsafe-inline'" not in policy
        assert "img-src 'self' data: " in policy and "https://learn.microsoft.com" in policy
        page = response.text
        assert "<script>alert(1)" not in page and "&lt;script&gt;alert(1)" in page
        assert 'href="/archive?q=Storage"' in page
        for anchor in ("article", "environment", "actions"):
            assert f'<section id="{anchor}"' in page and f'href="#{anchor}"' in page
        assert ">9,000개</td>" in page and "구독\u00a02개" in page
        # 묶음이 여러 개여도 검색창은 하나다.
        assert page.count('class="finder"') == 1
        assert f'data-source="/api/archive/analyses/{ARCHIVE_ID}/resources"' in page

    def test_owners_find_their_resources_in_a_large_group(self, client):
        base = f"/api/archive/analyses/{ARCHIVE_ID}/resources"
        page = client.get(base, params={"group": "G1", "q": "shop 01", "limit": 5}).json()
        assert (page["total"], page["stored"], page["complete"]) == (11, 60, False)
        assert len(page["items"]) == 5
        assert {item["subscription"] for item in page["items"]} == {"prod-shop"}
        assert page["items"][0]["settings"] == {"minimumTls": "TLS1_0"}
        assert page["items"][0]["portal_url"].startswith("https://portal.azure.com/#resource/")

        rest = client.get(base, params={"group": "G1", "q": "shop 01", "limit": 50, "offset": 5})
        assert len(rest.json()["items"]) == 6
        assert client.get(base, params={"group": "G9"}).status_code == 404

    def test_a_search_without_a_group_covers_the_whole_report(self, client):
        base = f"/api/archive/analyses/{ARCHIVE_ID}/resources"
        page = client.get(base, params={"q": "prod-order st"}).json()
        assert (page["total"], page["stored"], page["complete"]) == (30, 61, False)
        assert page["items"][-1]["name"] == "stone"
        assert page["items"][-1]["details"] == "minimumTls: TLS1_0"

        table = client.get(f"{base}.csv")
        rows = list(csv.DictReader(io.StringIO(table.text.lstrip("\ufeff"))))
        assert len(rows) == 61 and rows[-1]["impact"].startswith("TLS 1.0 허용")
        assert table.headers["content-disposition"].endswith(f'"{ARCHIVE_ID}.csv"')

    def test_the_csv_opens_in_a_spreadsheet_without_running_formulas(self, client):
        response = client.get(
            f"/api/archive/analyses/{ARCHIVE_ID}/resources.csv", params={"group": "G1"}
        )
        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.text.startswith("\ufeff")
        rows = list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff"))))
        assert len(rows) == 60
        assert rows[0]["name"].startswith("'=cmd")
        assert rows[1]["subscription"] == "prod-order" and rows[1]["minimumTls"] == "TLS1_0"

    def test_the_api_returns_the_stored_document(self, client, document):
        listing = client.get("/api/archive/analyses")
        assert listing.json()["items"][0]["headline"] == document.report.headline
        detail = client.get(f"/api/archive/analyses/{ARCHIVE_ID}")
        assert detail.json() == document.model_dump(mode="json")

    def test_unknown_entries_and_inverted_ranges_are_rejected(self, client):
        unknown = "8211694095999-ffffffffffffffffffffffffffffffff"
        assert client.get(f"/api/archive/analyses/{unknown}").status_code == 404
        assert client.get(f"/archive/{unknown}").status_code == 404
        response = client.get(
            "/api/archive/analyses",
            params={
                "analyzed_after": "2026-08-31T00:00:00Z",
                "analyzed_before": "2026-08-01T00:00:00Z",
            },
        )
        assert response.status_code == 422
