"""FastAPI application entry point for AzBrief Enterprise."""

import os
from contextlib import asynccontextmanager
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
from src.agent.hosted_client import HostedAgentAnalyzer
from src.agent.telemetry import flush_telemetry
from src.archive.models import ArchiveReceipt, ArchiveSource
from src.archive.router import router as archive_router
from src.archive.service import ArchiveService
from src.config import get_settings
from src.email.service import EmailService
from src.logging_config import setup_logging
from src.middleware import verify_api_key
from src.orchestrator import register_services
from src.rss.parser import AzureUpdate, AzureUpdateParser

# Allowed domains for update URLs (SSRF prevention)
_ALLOWED_URL_DOMAINS = {
    "azure.microsoft.com",
    "www.microsoft.com",
    "learn.microsoft.com",
    "azure.com",
}

# Suppress verbose console output in App Service mode
os.environ.setdefault("AZBRIEF_VERBOSE", "false")
os.environ.setdefault("AZBRIEF_RUNTIME", "app-service")

# Configure structured logging (centralized)
setup_logging(file_enabled=False)  # App Service: stdout only, no file

logger = get_logger()

# Global instances
analyzer: Optional[HostedAgentAnalyzer] = None
email_service: Optional[EmailService] = None
rss_parser: Optional[AzureUpdateParser] = None
archive_service: Optional[ArchiveService] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    global analyzer, archive_service, email_service, rss_parser

    logger.info("Initializing AzBrief application")

    # The App Service web app owns the control plane only. All model-mediated analysis
    # and subscriber customization execute in the Foundry Hosted Agent.
    settings = get_settings()
    analyzer = HostedAgentAnalyzer(settings)
    email_service = EmailService()
    rss_parser = AzureUpdateParser()
    archive_service = ArchiveService(settings=settings)

    # Expose them to orchestrated runs and the admin console.
    register_services(analyzer, email_service, rss_parser, archive_service)

    logger.info(
        "AzBrief application started",
        foundry_hosted_agent=settings.foundry_hosted_agent_name,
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
    """Response model for analyze endpoint."""

    status: str
    update_id: str
    update_title: str
    is_relevant: bool
    relevance: str
    relevance_reason: str
    affected_resources_count: int
    recommendations_count: int
    email_sent: bool
    archive_id: str = ""
    archive_url: str = ""


class HealthResponse(BaseModel):
    """Response model for health check."""

    status: str
    version: str
    host_platform: str = "app_service"


# Endpoints
@app.get("/health", response_model=HealthResponse)
@app.get("/api/health", response_model=HealthResponse, include_in_schema=False)
async def health_check():
    """Health check endpoint with dependency verification (pre-RBAC safe HTTP 200)."""
    checks: dict[str, str] = {}

    # Check Azure credential
    try:
        from src.config import get_azure_credential

        cred = get_azure_credential()
        cred.get_token("https://management.azure.com/.default")
        checks["azure_credential"] = "ok"
    except Exception as e:
        logger.warning("health_credential_failed", error_type=type(e).__name__)
        checks["azure_credential"] = f"error: {str(e)[:80]}"

    # Check the full-analysis Hosted Agent configuration. The control plane no
    # longer initializes Prompt Agent SDK clients or a local LangGraph runtime.
    settings = get_settings()
    if settings.use_hosted_agent:
        checks["hosted_agent"] = f"configured ({settings.foundry_hosted_agent_name})"
    else:
        checks["hosted_agent"] = (
            "error: FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_HOSTED_AGENT_NAME are required"
        )

    has_errors = any("error" in v for v in checks.values())
    status = "degraded" if has_errors else "healthy"

    return HealthResponse(status=status, version="0.1.0", host_platform="app_service")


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
        "docs": "/docs",
    }


@app.post("/api/analyze", response_model=AnalyzeResponse)
async def analyze_update(
    request: AnalyzeRequest,
    background_tasks: BackgroundTasks,
    _api_key: str = Depends(verify_api_key),
):
    """Analyze through the public API and persist the canonical result."""
    return await _analyze_update(request, background_tasks, ArchiveSource.API_ANALYZE)


async def _analyze_update(
    request: AnalyzeRequest,
    background_tasks: BackgroundTasks,
    source: ArchiveSource,
) -> AnalyzeResponse:
    """Analyze an Azure Update and optionally send email notification.

    Args:
        request: Analysis request containing update URL
        background_tasks: FastAPI background tasks

    Returns:
        Analysis result summary
    """
    global analyzer, archive_service, email_service, rss_parser

    if not analyzer or not rss_parser:
        raise HTTPException(status_code=500, detail="Services not initialized")

    logger.info("Received analyze request", update_url=request.update_url)

    try:
        # Fetch update details
        update = await rss_parser.get_update_by_url(request.update_url)

        if not update:
            # Try to fetch details directly from URL
            details = await rss_parser.fetch_update_details(request.update_url)
            update = AzureUpdate(
                id=request.update_url,
                title=details.get("title", "Unknown Update"),
                description=details.get("content", ""),
                link=request.update_url,
                published_date=None,
                categories=[],
                azure_services=[],
                update_type=None,
                status=None,
            )

        # Analyze the update
        result = await analyzer.analyze_update(update)
        receipt = ArchiveReceipt(archived=False)
        if archive_service is not None:
            try:
                receipt = await archive_service.archive_analysis(update, result, source)
                if archive_service.configured and not receipt.archived:
                    raise RuntimeError("configured archive did not persist the analysis")
            except Exception as exc:
                logger.error(
                    "analysis_archive_failed",
                    update_id=update.id,
                    source=source.value,
                    error=str(exc),
                )
                raise HTTPException(
                    status_code=503,
                    detail="Analysis completed but archive persistence failed.",
                )

        # Send email in background if requested
        email_sent = False
        archive_url = (
            archive_service.detail_url(receipt.archive_id)
            if archive_service is not None and receipt.archived
            else ""
        )
        if (
            request.send_email
            and (result.should_notify or not get_settings().report_filtering_enabled)
            and email_service
        ):
            subscribers = await get_admin_configuration().get_subscribers()
            selected_subscribers = subscribers
            if request.recipient_email:
                recipient_key = request.recipient_email.strip().casefold()
                selected_subscribers = [
                    subscriber
                    for subscriber in subscribers
                    if subscriber.email.strip().casefold() == recipient_key
                ]
            if selected_subscribers:
                # Send personalized reports per subscriber
                background_tasks.add_task(
                    email_service.send_to_subscribers,
                    update,
                    result,
                    analyzer,
                    selected_subscribers,
                    archive_url,
                )
            else:
                # Single recipient (explicitly specified or existing default)
                background_tasks.add_task(
                    email_service.send_analysis_report,
                    update,
                    result,
                    request.recipient_email,
                    archive_url=archive_url,
                )
            email_sent = True

        return AnalyzeResponse(
            status="success",
            update_id=result.update_id,
            update_title=result.update_title,
            is_relevant=result.should_notify,
            relevance=result.relevance.value,
            relevance_reason=result.relevance_reason[:200],
            affected_resources_count=len(result.affected_resources),
            recommendations_count=len(result.recommendations),
            email_sent=email_sent,
            archive_id=receipt.archive_id,
            archive_url=archive_url,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Analysis failed", error=str(e), update_url=request.update_url)
        raise HTTPException(
            status_code=500, detail="Analysis failed. Check server logs for details."
        )
