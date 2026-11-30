"""Authentication and authorization for the AzBrief admin surface.

Identity comes from the App Service built-in authentication (Easy Auth)
module, which validates the Entra ID token before the request reaches this
process and injects ``X-MS-CLIENT-PRINCIPAL*`` headers. The App Service
template requires authentication on every admin and archive path, so an
unauthenticated request never reaches this code and cannot forge those headers.

Everything here fails closed: the admin surface is off unless explicitly
enabled, and an empty allow-list denies every principal rather than defaulting
to open access.
"""

from __future__ import annotations

from fastapi import HTTPException, Request
from structlog import get_logger

from src.admin.configuration import get_admin_configuration
from src.config import get_settings
from src.ui.auth import (
    PRINCIPAL_HEADER,
    PRINCIPAL_ID_HEADER,
    PRINCIPAL_NAME_HEADER,
    AdminPrincipal,
    EasyAuthPrincipal,
    enforce_same_origin_mutation,
    extract_principal,
    password_session_manager,
)

logger = get_logger()

__all__ = [
    "AdminPrincipal",
    "EasyAuthPrincipal",
    "PRINCIPAL_HEADER",
    "PRINCIPAL_ID_HEADER",
    "PRINCIPAL_NAME_HEADER",
    "extract_principal",
    "require_admin",
]


async def require_admin(request: Request) -> AdminPrincipal:
    """FastAPI dependency guarding every admin route.

    Raises:
        HTTPException: 404 when the admin surface is disabled (the route should
            not advertise its existence), 401 when unauthenticated, 403 when the
            principal is not on the allow-list.
    """
    settings = get_settings()

    if not settings.admin_ui_enabled:
        raise HTTPException(status_code=404, detail="Not Found")

    if not settings.admin_require_auth:
        return AdminPrincipal(id="local", name="local-development")

    if getattr(settings, "auth_provider", "entra") == "password":
        enforce_same_origin_mutation(request)
        password_session_manager._resolve_verifier(settings)
        principal = extract_principal(request)
        if principal is None:
            logger.warning("admin_auth_missing", path=request.url.path, provider="password")
            raise HTTPException(
                status_code=401,
                detail="Authentication required. Sign in at /login.",
            )
        logger.info("admin_auth_ok", path=request.url.path, principal=principal.display)
        return principal

    principal = extract_principal(request)
    if principal is None:
        logger.warning("admin_auth_missing", path=request.url.path)
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in through the configured Entra ID provider.",
        )

    allowed = settings.get_admin_allowed_principals()
    if principal.identifiers & allowed:
        logger.info("admin_auth_ok", path=request.url.path, principal=principal.display)
        return principal

    try:
        allowed = await get_admin_configuration().get_admin_principals()
    except Exception as exc:
        logger.error("admin_configuration_read_failed", error=type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not read administrator configuration.")

    if not (principal.identifiers & allowed):
        logger.warning(
            "admin_auth_forbidden",
            path=request.url.path,
            principal=principal.display,
            allow_list_configured=bool(allowed),
        )
        raise HTTPException(status_code=403, detail="This account is not an AzBrief administrator.")

    logger.info("admin_auth_ok", path=request.url.path, principal=principal.display)
    return principal
