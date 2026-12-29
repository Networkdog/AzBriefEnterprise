"""FastAPI application entry point for AzBrief Enterprise."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from structlog import get_logger
from structlog.contextvars import bound_contextvars

from src.admin.auth_routes import router as auth_router
from src.admin.configuration import get_admin_configuration
from src.admin.router import router as admin_router
from src.agent.analyzer import UpdateAnalyzer
from src.agent.telemetry import flush_telemetry
from src.archive.models import ArchiveSource
from src.archive.router import router as archive_router
from src.archive.service import ArchiveService
from src.config import get_azure_credential, get_settings
from src.delivery import deliver_digest
from src.email.service import EmailService
from src.logging_config import setup_logging
from src.middleware import verify_api_key
from src.orchestrator import ArchiveWriteError, explain_update, register_services
from src.rss.parser import AzureUpdateParser

# Allowed domains for update URLs (SSRF prevention)
_ALLOWED_URL_DOMAINS = {
    "azure.microsoft.com",
    "www.microsoft.com",
    "learn.microsoft.com",
    "azure.com",
}

# Configure structured logging (centralized)
setup_logging(file_enabled=False)  # App Service: stdout only, no file

logger = get_logger()

# Global instances
analyzer: Optional[UpdateAnalyzer] = None
email_service: Optional[EmailService] = None
rss_parser: Optional[AzureUpdateParser] = None
archive_service: Optional[ArchiveService] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    global analyzer, archive_service, email_service, rss_parser

    logger.info("Initializing AzBrief application")

    settings = get_settings()
    analyzer = UpdateAnalyzer(settings, organization=get_admin_configuration().get_organization)
    email_service = EmailService()
    rss_parser = AzureUpdateParser()
    archive_service = ArchiveService(settings=settings)

    # Expose them to orchestrated runs and the admin console.
    register_services(analyzer, email_service, rss_parser, archive_service)

    logger.info(
        "AzBrief application started",
        foundry_configured=settings.use_foundry,
        admin_ui=settings.admin_ui_enabled,
    )

    try:
        yield
    finally:
        try:
            if analyzer:
                await analyzer.close()
        finally:
            flush_telemetry()

    logger.info("Shutting down AzBrief application")


app = FastAPI(
    title="AzBrief",
    description="Azure Update Intelligence Agent - Personalized update analysis service for Azure administrators",
    version="0.1.0",
    lifespan=lifespan,
    # The generated pages load scripts from a CDN and describe the API to anonymous callers.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(archive_router)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Attach baseline security headers to every response.

    The admin page sets its own Content-Security-Policy with a per-request
    nonce, so an existing header is never overwritten here.
    """
    with bound_contextvars(http_request_id=uuid4().hex):
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "http_request_failed",
                method=request.method,
                route=getattr(request.scope.get("route"), "path", "unmatched"),
            )
            raise
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


# Request/Response Models
class AnalyzeRequest(BaseModel):
    """Request model for analyze endpoint."""

    update_url: str = Field(..., description="Azure Update URL to analyze")
    recipient_email: Optional[str] = Field(
        None, description="Optional override for recipient email"
    )
    send_email: bool = Field(True, description="Whether to send email notification")

    @field_validator("update_url")
    @classmethod
    def validate_update_url(cls, v: str) -> str:
        """Validate that update_url points to an allowed Microsoft domain."""
        parsed = urlparse(v)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("URL must use http or https scheme")
        hostname = (parsed.hostname or "").lower()
        if not any(hostname == d or hostname.endswith(f".{d}") for d in _ALLOWED_URL_DOMAINS):
            raise ValueError(
                f"URL domain '{hostname}' is not allowed. "
                f"Only Microsoft Azure domains are accepted."
            )
        return v


class AnalyzeResponse(BaseModel):
    """Summary of one finished explainer."""

    status: str
    update_id: str
    update_title: str
    headline: str
    summary: str
    is_relevant: bool
    relevance: str
    affected_resources_count: int
    action_count: int
    email_sent: bool
    archive_id: str = ""
    archive_url: str = ""


# App Service keeps answering from the old version until the new one is up. The deployment scripts
# compare this with the time of the upload.
STARTED_AT = datetime.now(timezone.utc)


class HealthResponse(BaseModel):
    """Response model for health check."""

    status: str
    version: str
    started_at: datetime
    host_platform: str = "app_service"


# Endpoints
@app.get("/health", response_model=HealthResponse)
@app.get("/api/health", response_model=HealthResponse, include_in_schema=False)
async def health_check():
    """Health check endpoint with dependency verification (pre-RBAC safe HTTP 200)."""
    checks: dict[str, str] = {}

    def acquire_token() -> None:
        get_azure_credential().get_token("https://management.azure.com/.default")

    try:
        await asyncio.to_thread(acquire_token)
        checks["azure_credential"] = "ok"
    except Exception as e:
        logger.warning("health_credential_failed", error_type=type(e).__name__)
        checks["azure_credential"] = f"error: {str(e)[:80]}"

    checks["foundry"] = (
        "configured"
        if get_settings().use_foundry
        else "error: FOUNDRY_PROJECT_ENDPOINT is required"
    )

    has_errors = any("error" in v for v in checks.values())
    status = "degraded" if has_errors else "healthy"

    return HealthResponse(status=status, version="0.1.0", started_at=STARTED_AT)


@app.get("/")
async def root(request: Request):
    """Root endpoint — redirects browsers to /admin in built-in password mode."""
    settings = get_settings()
    accept = request.headers.get("accept", "").lower()
    if (
        getattr(settings, "auth_provider", "entra") == "password"
        and settings.admin_ui_enabled
        and "text/html" in accept
    ):
        return RedirectResponse(url="/admin", status_code=302)
    return {
        "name": "AzBrief",
        "description": "Azure Update Intelligence Agent",
        "version": "0.1.0",
    }


@app.post("/api/analyze", response_model=AnalyzeResponse)
async def analyze_update(
    request: AnalyzeRequest,
    background_tasks: BackgroundTasks,
    _api_key: str = Depends(verify_api_key),
) -> AnalyzeResponse:
    """Explain one update, archive the report, and optionally send it by email."""
    if not analyzer or not rss_parser:
        raise HTTPException(status_code=500, detail="Services not initialized")

    logger.info("analyze_requested", update_url=request.update_url)
    try:
        update = await rss_parser.find_update(request.update_url)
        item, receipt = await explain_update(
            update,
            analyzer=analyzer,
            archive_service=archive_service,
            source=ArchiveSource.API_ANALYZE,
        )
    except ArchiveWriteError as exc:
        logger.error("analysis_archive_failed", error=str(exc))
        raise HTTPException(
            status_code=503, detail="Analysis completed but archive persistence failed."
        ) from exc
    except Exception as exc:
        logger.error(
            "analyze_failed",
            error=str(exc),
            error_type=type(exc).__name__,
            update_url=request.update_url,
        )
        raise HTTPException(
            status_code=500, detail="Analysis failed. Check server logs for details."
        ) from exc

    send = request.send_email and email_service is not None
    if send:
        background_tasks.add_task(
            deliver_digest,
            [item],
            analyzer=analyzer,
            email_service=email_service,
            recipient=request.recipient_email or "",
        )
    report = item.report
    return AnalyzeResponse(
        status="success",
        update_id=report.update_id,
        update_title=report.update_title,
        headline=report.headline,
        summary=report.summary,
        is_relevant=report.applies,
        relevance=report.relevance.value,
        affected_resources_count=report.resource_count,
        action_count=len(report.actions),
        email_sent=send,
        archive_id=receipt.archive_id,
        archive_url=item.archive_url,
    )
