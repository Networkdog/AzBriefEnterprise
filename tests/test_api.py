"""Tests for FastAPI endpoints."""

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.archive.models import ArchiveReceipt


@pytest.fixture
def app():
    """Create test FastAPI app with mocked globals."""
    from src.main import app

    return app


@pytest.fixture
def client(app):
    """Create test client."""
    return TestClient(app)


class TestHealthEndpoint:
    """Test /health endpoint."""

    def test_health_returns_200(self, client):
        """Health endpoint returns 200."""
        with patch("src.main.get_settings") as mock_settings:
            settings = MagicMock()
            settings.use_foundry = True
            mock_settings.return_value = settings
            with patch("src.main.get_azure_credential") as mock_cred:
                mock_cred.return_value.get_token.return_value = MagicMock()
                response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        # The deployment scripts compare this with the time of the upload as text.
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d.*Z", data["started_at"])
        assert "version" in data

    def test_health_degraded_when_credential_fails(self, client):
        """Health returns degraded when Azure credential fails."""
        with patch("src.main.get_settings") as mock_settings:
            settings = MagicMock()
            settings.use_foundry = True
            mock_settings.return_value = settings
            with patch("src.main.get_azure_credential", side_effect=Exception("Auth failed")):
                response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "degraded"


class TestRootEndpoint:
    """Test / endpoint."""

    def test_root_returns_info(self, client):
        """Root endpoint returns app info."""
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "AzBrief"
        assert "version" in data

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_the_api_is_not_described_to_anonymous_callers(self, client, path):
        assert client.get(path).status_code == 404


@pytest.mark.asyncio
async def test_unhandled_http_error_is_logged_without_query_or_headers():
    from starlette.requests import Request
    from structlog.testing import capture_logs

    from src.main import security_headers

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/synthetic/private-input",
            "query_string": b"token=private-query",
            "headers": [(b"authorization", b"Bearer private-header")],
            "route": SimpleNamespace(path="/synthetic/{item}"),
        }
    )
    error = RuntimeError("synthetic unhandled failure")
    with capture_logs() as events:
        with pytest.raises(RuntimeError) as raised:
            await security_headers(request, AsyncMock(side_effect=error))
    assert raised.value is error
    failure = next(event for event in events if event["event"] == "http_request_failed")
    assert failure["method"] == "GET"
    assert failure["route"] == "/synthetic/{item}"
    assert "private-query" not in str(failure)
    assert "private-header" not in str(failure)


URL = "https://azure.microsoft.com/updates?id=123456"


class TestAnalyzeEndpoint:
    """Test /api/analyze endpoint."""

    @pytest.fixture(autouse=True)
    def caller_with_a_key(self, app):
        from src.middleware import verify_api_key

        app.dependency_overrides[verify_api_key] = lambda: "key"
        yield
        del app.dependency_overrides[verify_api_key]

    @pytest.fixture
    def services(self, monkeypatch, factory):
        """Replace the application services; ``archive`` and ``delivered`` can be inspected."""
        import src.main as main_module

        class Archive:
            configured = True
            sources: list[str] = []
            error: Exception | None = None

            async def archive_report(self, _update, _report, source, run_id=""):
                self.sources.append(source.value)
                if self.error:
                    raise self.error
                return ArchiveReceipt(
                    archived=True,
                    archive_id="8211694095999-0123456789abcdef0123456789abcdef",
                    object_name="entries/item.json",
                )

            def detail_url(self, archive_id):
                return f"https://archive.example/archive/{archive_id}"

        delivered = []

        async def deliver(items, **options):
            delivered.append((items, options["recipient"]))
            return True

        archive = Archive()
        archive.sources = []
        monkeypatch.setattr(
            main_module,
            "rss_parser",
            SimpleNamespace(find_update=AsyncMock(return_value=factory.update())),
        )
        monkeypatch.setattr(
            main_module,
            "analyzer",
            SimpleNamespace(analyze_update=AsyncMock(return_value=factory.report())),
        )
        monkeypatch.setattr(main_module, "archive_service", archive)
        monkeypatch.setattr(main_module, "email_service", object())
        monkeypatch.setattr(main_module, "deliver_digest", deliver)
        return SimpleNamespace(archive=archive, delivered=delivered, main=main_module)

    @pytest.mark.parametrize(
        "url", ["https://evil.com/malware", "ftp://azure.microsoft.com/updates?id=1"]
    )
    def test_analyze_rejects_foreign_addresses(self, client, url):
        assert client.post("/api/analyze", json={"update_url": url}).status_code == 422

    def test_the_report_is_archived_and_summarized(self, client, services):
        response = client.post("/api/analyze", json={"update_url": URL, "send_email": False})
        assert response.status_code == 200
        data = response.json()
        assert (data["is_relevant"], data["relevance"]) == (True, "relevant")
        assert (data["affected_resources_count"], data["action_count"]) == (1, 1)
        assert data["archive_url"].endswith("0123456789abcdef")
        assert data["email_sent"] is False
        assert services.archive.sources == ["api_analyze"]
        assert services.delivered == []

    def test_email_goes_to_the_named_recipient_after_the_response(self, client, services):
        body = {"update_url": URL, "recipient_email": "reader@example.com"}
        assert client.post("/api/analyze", json=body).json()["email_sent"] is True
        [(items, recipient)] = services.delivered
        assert recipient == "reader@example.com"
        assert items[0].archive_url.startswith("https://archive.example/archive/")

    def test_a_failed_archive_or_analysis_is_an_error(self, client, services):
        services.archive.error = RuntimeError("blob unavailable")
        response = client.post("/api/analyze", json={"update_url": URL})
        assert response.status_code == 503
        assert services.delivered == []

        services.main.analyzer.analyze_update.side_effect = RuntimeError("secret detail")
        response = client.post("/api/analyze", json={"update_url": URL})
        assert response.status_code == 500 and "secret" not in response.text

    def test_analyze_returns_500_when_not_initialized(self, client, monkeypatch):
        monkeypatch.setattr("src.main.analyzer", None)
        assert client.post("/api/analyze", json={"update_url": URL}).status_code == 500


class TestAPIAuthentication:
    """Test API key authentication."""

    def test_nothing_is_analyzed_while_no_key_is_configured(self, client, monkeypatch):
        analyzer = SimpleNamespace(analyze_update=AsyncMock())
        monkeypatch.setattr("src.main.analyzer", analyzer)
        with patch("src.middleware.get_settings", return_value=MagicMock(api_key="")):
            response = client.post("/api/analyze", json={"update_url": URL})
        assert response.status_code == 403
        analyzer.analyze_update.assert_not_awaited()

    def test_api_rejects_missing_key(self, client):
        """When API key is configured, missing key returns 401."""
        with patch("src.middleware.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key-123"
            mock_settings.return_value = settings

            response = client.post(
                "/api/analyze",
                json={"update_url": "https://azure.microsoft.com/updates?id=1"},
            )
            assert response.status_code == 401

    def test_api_rejects_wrong_key(self, client):
        """When API key is configured, wrong key returns 403."""
        with patch("src.middleware.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key-123"
            mock_settings.return_value = settings

            response = client.post(
                "/api/analyze",
                json={"update_url": "https://azure.microsoft.com/updates?id=1"},
                headers={"X-API-Key": "wrong-key"},
            )
            assert response.status_code == 403
