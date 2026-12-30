"""Authenticated pages and JSON API of the report archive."""

from __future__ import annotations

import csv
import io
import secrets
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from structlog import get_logger

from src.agent.models import ImpactGroup
from src.archive.auth import require_archive_reader
from src.archive.models import ArchiveDocument, ArchiveQuery, ArchiveSource
from src.archive.page import render_archive_page, render_article_page
from src.archive.service import get_archive_service
from src.config import get_settings
from src.middleware import rate_limiter
from src.report_html import portal_resource_url, setting_words
from src.services.archive import ArchiveCursorError, ArchiveIntegrityError
from src.services.microsoft_learn import ALLOWED_FETCH_DOMAINS
from src.ui import DEFAULT_WEB_UI_LANGUAGE
from src.ui.auth import AdminPrincipal, extract_principal, sign_in_redirect_url

logger = get_logger()
router = APIRouter(tags=["archive"])


PROFILE = "Azure Update Intelligence"


def _html_response(content: str, nonce: str) -> HTMLResponse:
    images = " ".join(f"https://{host}" for host in sorted(ALLOWED_FETCH_DOMAINS))
    csp = (
        "default-src 'none'; "
        f"style-src 'nonce-{nonce}'; "
        f"script-src 'nonce-{nonce}'; "
        "connect-src 'self'; "
        "font-src 'self'; "
        f"img-src 'self' data: {images}; "
        "form-action 'none'; "
        "frame-ancestors 'none'; "
        "base-uri 'none'"
    )
    return HTMLResponse(
        content=content,
        headers={"Content-Security-Policy": csp, "Cache-Control": "private, no-store"},
    )


async def _authorize_page(request: Request):
    settings = get_settings()
    if not settings.archive_ui_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    if settings.archive_require_auth and extract_principal(request) is None:
        target = request.url.path
        if request.url.query:
            target += "?" + request.url.query
        return RedirectResponse(
            url=sign_in_redirect_url(target, getattr(settings, "auth_provider", "entra")),
            status_code=302,
        )
    return await require_archive_reader(request)


async def _load(archive_id: str) -> ArchiveDocument:
    try:
        document = await get_archive_service().get(archive_id)
    except ArchiveIntegrityError as exc:
        logger.error("archive_detail_corrupt", archive_id=archive_id, error=str(exc))
        raise HTTPException(
            status_code=502, detail="Archive entry failed integrity checks."
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Archive entry was not found.") from exc
    except Exception as exc:
        logger.error("archive_detail_failed", archive_id=archive_id, error=str(exc))
        raise HTTPException(status_code=502, detail="Archive storage could not be read.") from exc
    if document is None:
        raise HTTPException(status_code=404, detail="Archive entry was not found.")
    return document


@router.get("/archive", response_class=HTMLResponse, include_in_schema=False)
async def archive_page(request: Request):
    """Serve the searchable list of reports."""
    authorized = await _authorize_page(request)
    if isinstance(authorized, RedirectResponse):
        return authorized
    nonce = secrets.token_urlsafe(16)
    page = render_archive_page(
        nonce=nonce,
        profile=PROFILE,
        user=authorized.display,
        language=request.query_params.get("lang", DEFAULT_WEB_UI_LANGUAGE),
        admin_enabled=get_settings().admin_ui_enabled,
    )
    return _html_response(page, nonce)


@router.get("/archive/{archive_id}", response_class=HTMLResponse, include_in_schema=False)
async def archive_article_page(archive_id: str, request: Request):
    """Serve one report as an article."""
    authorized = await _authorize_page(request)
    if isinstance(authorized, RedirectResponse):
        return authorized
    document = await _load(archive_id)
    nonce = secrets.token_urlsafe(16)
    query = f"?{request.url.query}" if request.url.query else ""
    page = render_article_page(
        document,
        nonce=nonce,
        profile=PROFILE,
        user=authorized.display,
        back_url=f"/archive{query}",
        admin_enabled=get_settings().admin_ui_enabled,
    )
    return _html_response(page, nonce)


@router.get("/api/archive/analyses")
async def list_archive_analyses(
    request: Request,
    response: Response,
    _: AdminPrincipal = Depends(require_archive_reader),
    q: str = Query(default="", max_length=200),
    service: str = Query(default="", max_length=200),
    category: str = Query(default="", max_length=100),
    relevance: str = Query(default="", max_length=50),
    importance: str = Query(default="", max_length=50),
    impact_level: str = Query(default="", max_length=50),
    source: Optional[ArchiveSource] = None,
    update_id: str = Query(default="", max_length=2_000),
    analyzed_after: Optional[datetime] = None,
    analyzed_before: Optional[datetime] = None,
    published_after: Optional[datetime] = None,
    published_before: Optional[datetime] = None,
    limit: int = Query(default=25, ge=1, le=50),
    cursor: str = Query(default="", max_length=512),
) -> dict:
    """Return a bounded metadata-only page of archive summaries."""
    rate_limiter.check(request)
    try:
        query = ArchiveQuery(
            q=q,
            service=service,
            category=category,
            relevance=relevance,
            importance=importance,
            impact_level=impact_level,
            source=source,
            update_id=update_id,
            analyzed_after=analyzed_after,
            analyzed_before=analyzed_before,
            published_after=published_after,
            published_before=published_before,
            limit=limit,
            cursor=cursor,
        )
        page = await get_archive_service().list(query)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Archive query range is invalid.") from exc
    except ArchiveCursorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("archive_list_failed", error=str(exc))
        raise HTTPException(status_code=502, detail="Archive storage could not be read.") from exc
    response.headers["Cache-Control"] = "private, no-store"
    return page.model_dump(mode="json")


@router.get("/api/archive/analyses/{archive_id}")
async def get_archive_analysis(
    archive_id: str,
    request: Request,
    response: Response,
    _: AdminPrincipal = Depends(require_archive_reader),
) -> dict:
    """Return the complete stored document."""
    rate_limiter.check(request)
    document = await _load(archive_id)
    response.headers["Cache-Control"] = "private, no-store"
    return document.model_dump(mode="json")


def _groups(document: ArchiveDocument, group_id: str) -> list[ImpactGroup]:
    """The impact group with an id, or all of them without one."""
    groups = document.report.impact_groups
    found = [group for group in groups if group_id in ("", group.id)]
    if not found:
        raise HTTPException(status_code=404, detail="Impact group was not found.")
    return found


@router.get("/api/archive/analyses/{archive_id}/resources")
async def list_archive_resources(
    archive_id: str,
    request: Request,
    response: Response,
    group: str = Query(default="", max_length=16),
    _: AdminPrincipal = Depends(require_archive_reader),
    q: str = Query(default="", max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Search the resources of a report by subscription, resource group, or resource name."""
    rate_limiter.check(request)
    found = _groups(await _load(archive_id), group)
    words = q.casefold().split()
    matches = [
        (impact, item)
        for impact in found
        for item in impact.resources
        if all(
            word in f"{item.display_name} {item.resource_group} {item.subscription_id}".casefold()
            for word in words
        )
    ]
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "total": len(matches),
        "stored": sum(len(impact.resources) for impact in found),
        "complete": all(impact.complete for impact in found),
        "items": [
            {
                "impact": impact.label,
                "subscription": item.subscription_name or item.subscription_id,
                "name": item.name,
                "resource_group": item.resource_group,
                "settings": item.settings,
                "details": setting_words(item.settings),
                "portal_url": portal_resource_url(item.id),
            }
            for impact, item in matches[offset : offset + limit]
        ],
    }


@router.get("/api/archive/analyses/{archive_id}/resources.csv")
async def download_archive_resources(
    archive_id: str,
    request: Request,
    group: str = Query(default="", max_length=16),
    _: AdminPrincipal = Depends(require_archive_reader),
) -> Response:
    """Download the stored resources of a report for a spreadsheet."""
    rate_limiter.check(request)
    found = _groups(await _load(archive_id), group)
    rows = [(impact, item) for impact in found for item in impact.resources]
    settings = list(dict.fromkeys(name for _, item in rows for name in item.settings))
    name = f"{archive_id}-{found[0].id}" if group else archive_id
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "subscription",
            "subscription_id",
            "resource_group",
            "name",
            "type",
            "location",
            "impact",
            *settings,
            "id",
        ]
    )
    for impact, item in rows:
        values = [
            item.subscription_name,
            item.subscription_id,
            item.resource_group,
            item.name,
            item.type,
            item.location,
            impact.label,
            *(item.settings.get(name, "") for name in settings),
            item.id,
        ]
        writer.writerow([_spreadsheet_text(value) for value in values])
    return Response(
        # BOM이 없으면 Excel이 한글을 깨뜨린다.
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.csv"',
            "Cache-Control": "private, no-store",
        },
    )


def _spreadsheet_text(value: str) -> str:
    """Keep a spreadsheet from running a resource name or tag value as a formula."""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value
