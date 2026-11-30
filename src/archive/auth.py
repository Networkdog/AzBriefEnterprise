"""Fail-closed authorization for the authenticated analysis archive."""

from fastapi import HTTPException, Request
from structlog import get_logger

from src.admin.configuration import get_admin_configuration
from src.config import get_settings
from src.ui.auth import (
    AdminPrincipal,
    enforce_same_origin_mutation,
    extract_principal,
    password_session_manager,
)

logger = get_logger()


async def require_archive_reader(request: Request) -> AdminPrincipal:
    """Authorize an archive reader from EasyAuth headers or built-in password session."""
    settings = get_settings()
    if not settings.archive_ui_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    if not settings.archive_require_auth:
        return AdminPrincipal(id="local", name="local-development")

    if getattr(settings, "auth_provider", "entra") == "password":
        enforce_same_origin_mutation(request)
        password_session_manager._resolve_verifier(settings)
        principal = extract_principal(request)
        if principal is None:
            logger.warning("archive_auth_missing", path=request.url.path, provider="password")
            raise HTTPException(
                status_code=401,
                detail="Authentication required. Sign in at /login.",
            )
        logger.info("archive_auth_ok", path=request.url.path, principal=principal.display)
        return principal

    principal = extract_principal(request)
    if principal is None:
        logger.warning("archive_auth_missing", path=request.url.path)
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in through the configured Entra ID provider.",
        )

    allowed = settings.get_archive_allowed_principals()
    if not (principal.identifiers & allowed):
        try:
            allowed |= await get_admin_configuration().get_managed_admin_principals()
        except Exception as exc:
            logger.error("archive_admin_configuration_read_failed", error=type(exc).__name__)
            raise HTTPException(status_code=503, detail="관리자 구성을 읽지 못했습니다.")

    if not (principal.identifiers & allowed):
        logger.warning(
            "archive_auth_forbidden",
            path=request.url.path,
            principal=principal.display,
            allow_list_configured=bool(allowed),
        )
        raise HTTPException(status_code=403, detail="This account cannot read the AzBrief archive.")
    logger.info("archive_auth_ok", path=request.url.path, principal=principal.display)
    return principal
