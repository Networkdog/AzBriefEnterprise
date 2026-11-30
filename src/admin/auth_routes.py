"""Built-in operator sign-in routes when ``AUTH_PROVIDER=password``."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from src.config import get_settings
from src.middleware import rate_limiter
from src.ui.auth import (
    SESSION_COOKIE_PLAIN,
    SESSION_COOKIE_SECURE,
    enforce_same_origin_mutation,
    extract_principal,
    extract_session_token,
    is_https_request,
    password_session_manager,
    sanitize_next_path,
    session_cookie_name,
)
from src.ui.login_page import render_login_page

router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    """Credentials submitted by the built-in sign-in form."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)
    next: str = Field(default="/admin", max_length=1024)


def _password_mode_enabled(settings) -> bool:
    return getattr(settings, "auth_provider", "entra") == "password" and (
        bool(getattr(settings, "admin_ui_enabled", False))
        or bool(getattr(settings, "archive_ui_enabled", False))
    )


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page(request: Request, next: str = "/admin"):
    """Serve the built-in operator login screen when password mode is enabled."""
    settings = get_settings()
    if not _password_mode_enabled(settings):
        raise HTTPException(status_code=404, detail="Not Found")

    safe_next = sanitize_next_path(next, default="/admin")
    if extract_principal(request) is not None:
        return RedirectResponse(url=safe_next, status_code=302)

    nonce = secrets.token_urlsafe(16)
    html = render_login_page(nonce=nonce, next_path=safe_next)
    csp = (
        "default-src 'none'; "
        f"style-src 'nonce-{nonce}'; "
        f"script-src 'nonce-{nonce}'; "
        "connect-src 'self'; "
        "font-src 'self'; "
        "img-src 'self' data:; "
        "form-action 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'none'"
    )
    return HTMLResponse(
        content=html,
        headers={"Content-Security-Policy": csp, "Cache-Control": "private, no-store"},
    )


@router.post("/api/auth/login")
async def login_submit(body: LoginRequest, request: Request, response: Response) -> dict:
    """Verify operator ID/password and set an HttpOnly session cookie."""
    settings = get_settings()
    if not _password_mode_enabled(settings):
        raise HTTPException(status_code=404, detail="Not Found")

    enforce_same_origin_mutation(request)
    client_ip = rate_limiter._get_client_key(request)
    token = password_session_manager.login(
        settings,
        username=body.username.strip(),
        password=body.password,
        client_ip=client_ip,
    )
    cookie_name = session_cookie_name(request)
    max_age = int(getattr(settings, "auth_session_hours", 8)) * 3600
    response.set_cookie(
        key=cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path="/",
    )
    response.headers["Cache-Control"] = "private, no-store"
    safe_next = sanitize_next_path(body.next, default="/admin")
    return {
        "authenticated": True,
        "username": settings.admin_username,
        "redirect_to": safe_next,
    }


@router.post("/api/auth/logout")
async def logout_submit(request: Request, response: Response) -> dict:
    """Revoke the active built-in session and clear session cookies."""
    settings = get_settings()
    if getattr(settings, "auth_provider", "entra") != "password":
        raise HTTPException(status_code=404, detail="Not Found")

    enforce_same_origin_mutation(request)
    token = extract_session_token(request)
    password_session_manager.logout(token)
    response.delete_cookie(SESSION_COOKIE_SECURE, path="/")
    response.delete_cookie(SESSION_COOKIE_PLAIN, path="/")
    response.headers["Cache-Control"] = "private, no-store"
    return {"authenticated": False, "redirect_to": "/login"}
