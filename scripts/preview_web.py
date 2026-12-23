"""Serve synthetic control surfaces on loopback without Azure calls or email delivery."""

from __future__ import annotations

import argparse
import secrets
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from structlog import get_logger

from scripts.preview_email import build_demo_items
from src.admin.page import render_admin_page
from src.admin.router import DiagnosticsRequest
from src.archive.models import (
    ArchiveAnalysisResultV1,
    ArchiveDocumentV1,
    ArchiveQuery,
    ArchiveSummary,
    ArchiveUpdateV1,
)
from src.archive.page import render_archive_page
from src.report_presentation import report_presentation

logger = get_logger()
_NOW = datetime(2026, 9, 10, 9, 0, tzinfo=timezone.utc)


def _documents() -> list[ArchiveDocumentV1]:
    examples = {language: build_demo_items(language)[:3] for language in ("en", "ko", "ja")}
    documents = []
    for index in range(30):
        language = ("en", "ko", "ja")[index % 3]
        example = examples[language][(index // 3) % 3]
        raw = example["result"].model_dump(mode="json")
        analyzed_at = _NOW - timedelta(hours=index * 6)
        documents.append(
            ArchiveDocumentV1(
                archive_id=f"{int(analyzed_at.timestamp() * 1000):013d}-{index + 1:032x}",
                analyzed_at=analyzed_at,
                source="admin_run" if index % 2 else "scheduled_digest",
                report_language=language,
                update=ArchiveUpdateV1.model_validate(
                    {
                        key: value
                        for key, value in asdict(example["update"]).items()
                        if key in ArchiveUpdateV1.model_fields
                    }
                ),
                result=ArchiveAnalysisResultV1.model_validate(
                    {
                        key: value
                        for key, value in raw.items()
                        if key in ArchiveAnalysisResultV1.model_fields
                    }
                ),
            )
        )
    return documents


def _matches(document: ArchiveDocumentV1, query: ArchiveQuery) -> bool:
    summary = ArchiveSummary.from_document(document)
    searchable = " ".join([summary.title, summary.one_line_summary, *summary.azure_services])
    if query.q.casefold() not in searchable.casefold():
        return False
    if query.service.casefold() not in ", ".join(summary.azure_services).casefold():
        return False
    for field in ("importance", "impact_level", "relevance", "source"):
        if getattr(query, field) and getattr(query, field) != getattr(summary, field):
            return False
    if query.category and query.category != summary.update_category:
        return False
    if query.analyzed_after and document.analyzed_at < query.analyzed_after:
        return False
    return not (query.analyzed_before and document.analyzed_at > query.analyzed_before)


def _synthetic_diagnostics(send_test_email: bool = False) -> dict:
    """Return a mixed live-diagnostics report so every result state renders."""
    from src.admin.diagnostics import (
        GROUP_TITLES,
        HINT_FOUNDRY_RBAC,
        HINT_KV_RBAC,
        HINT_STORAGE_NETWORK,
        DiagnosticGroup,
        DiagnosticResult,
        DiagnosticsReport,
        worst_status,
    )

    foundry = "contoso-ai.services.ai.azure.com"
    blob = "stazbrief.blob.core.windows.net"
    rows = [
        ("identity", "identity_foundry", "Token for Microsoft Foundry", "ok", "",
         "Token acquired for user-assigned 3f2a…9c1d.", "", None, "", "", 412),
        ("identity", "identity_storage", "Token for Azure Storage", "ok", "",
         "Token acquired for user-assigned 3f2a…9c1d.", "", None, "", "", 38),
        ("foundry", "foundry_agent", "Hosted Agent definition", "failed", foundry,
         "Foundry denied access to agent 'azbrief-analysis-hosted'.", HINT_FOUNDRY_RBAC,
         403, "PermissionDenied", "6b1f0c2e-8d4a-4b7e-9f3c-1a2b3c4d5e6f", 286),
        ("foundry", "foundry_roundtrip", "Hosted Agent round trip", "failed", foundry,
         "HTTP 403 (PermissionDenied)", HINT_FOUNDRY_RBAC, 403, "PermissionDenied",
         "req-hosted-1", 135),
        ("storage", "storage_checkpoint", "Digest checkpoint blob", "ok", blob,
         "Reachable; the blob is created after the first scheduled digest.", "", 404,
         "BlobNotFound", "", 74),
        ("storage", "storage_archive", "Archive container", "failed", blob,
         "The storage account rejected the request.", HINT_STORAGE_NETWORK, 403,
         "AuthorizationFailure", "a1b2c3d4-0000-4000-8000-000000000001", 61),
        ("key_vault", "key_vault_api_key", "API_KEY reference", "failed",
         "kv-azbrief.vault.azure.net/secrets/api-key",
         "The identity lacks secret read permission.", HINT_KV_RBAC, 403,
         "ForbiddenByRbac", "req-vault-1", 75),
        ("mail", "mail_logic_app", "Logic App trigger", "ok",
         "contoso-mail.azurewebsites.net",
         "Trigger reached. It rejected the missing mail fields as expected.",
         "", 400, "TriggerInputSchemaMismatch", "req-trigger-1", 512),
        ("mail", "mail_delivery", "Test email submission",
         "failed" if send_test_email else "skipped", "contoso-mail.azurewebsites.net",
         "Synthetic workflow failure: mail backend HTTP 403." if send_test_email
         else "Not tested. Trigger validation does not verify sender policy or delivery.",
         "Check the Office 365 connection." if send_test_email else "Select Send one test email.",
         502 if send_test_email else None, "", "run-mail-1" if send_test_email else "",
         614 if send_test_email else None),
        ("network", "network_rss", "Azure Update RSS feed", "ok", "www.microsoft.com",
         "Feed reachable.", "", 200, "", "", 233),
    ]
    results = [
        DiagnosticResult(
            group=group, id=probe_id, name=name, status=status, target=target,
            message=message, hint=hint, status_code=code, error_code=error_code,
            request_id=request_id, latency_ms=latency,
        )
        for (group, probe_id, name, status, target, message, hint, code, error_code,
             request_id, latency) in rows
    ]
    groups = [
        DiagnosticGroup(
            id=group_id,
            title=title,
            status=worst_status(result.status for result in members),
            results=members,
        )
        for group_id, title in GROUP_TITLES.items()
        if (members := [result for result in results if result.group == group_id])
    ]
    counts = {status: 0 for status in ("ok", "warning", "failed", "skipped")}
    for result in results:
        counts[result.status] += 1
    return DiagnosticsReport(
        ok=counts["failed"] == 0,
        checked_at=_NOW,
        duration_ms=4218,
        counts=counts,
        groups=groups,
    ).model_dump(mode="json")


def create_app() -> FastAPI:
    """Create a disposable preview with schema-validated reports and in-memory edits."""
    app = FastAPI(title="AzBrief synthetic web preview", docs_url=None, redoc_url=None)
    documents = _documents()
    subscribers = [
        {
            "email": "platform@example.com",
            "name": "Platform team",
            "role": "Cloud Architect",
            "language": "ko",
            "alert_level": "all",
            "managed": True,
            "focus_services": ["AKS", "Storage"],
        },
        {
            "email": "security@example.com",
            "name": "Security operations",
            "role": "Security Engineer",
            "language": "en",
            "alert_level": "important_and_above",
            "managed": True,
        },
        {
            "email": "operations@example.com",
            "name": "Deployment subscriber",
            "role": "Operations",
            "language": "ja",
            "alert_level": "all",
            "managed": False,
        },
    ]
    administrators = [
        {"principal": "owner@example.com", "managed": False},
        {"principal": "platform-admin@example.com", "managed": True},
    ]
    schedules = [
        {
            "time_utc": "00:00",
            "cron_expression": "0 0 * * *",
            "managed": False,
            "next_run_at": "2026-09-11T00:00:00Z",
        },
        {
            "time_utc": "09:00",
            "cron_expression": "0 9 * * *",
            "managed": True,
            "next_run_at": "2026-09-11T09:00:00Z",
        },
    ]
    runs = []
    partial_issues = [
        {
            "at": (_NOW - timedelta(hours=3, minutes=4)).isoformat(),
            "stage": "analysis",
            "message": "HostedAgentError: Hosted Agent request failed with HTTP 424 (code: "
            "upstream_timeout)",
            "update_id": "update-504312",
            "update_title": "Retirement: Azure Storage TLS 1.0 and 1.1 support",
            "error_type": "HostedAgentError",
            "status_code": 424,
            "trace_id": "4f0d2c1b9a8e4e53",
            "request_id": "9b8e6c2a-3d41-4f6b-9a71-0f1e2d3c4b5a",
            "week_range": "",
        },
        {
            "at": (_NOW - timedelta(hours=3, minutes=1)).isoformat(),
            "stage": "delivery",
            "message": "Digest was not delivered to recipient #2: MailTransportError: "
            "Microsoft Graph sendMail returned HTTP 403",
            "update_id": "",
            "update_title": "",
            "error_type": "MailTransportError",
            "status_code": 403,
            "trace_id": "",
            "request_id": "",
            "week_range": "",
        },
    ]
    for index, status in enumerate(("running", "completed", "failed", "partial")):
        runs.append(
            {
                "run_id": f"{index + 1:032x}",
                "status": status,
                "source": "admin_run",
                "selection": {"mode": "recent", "recent_count": 10},
                "total": 10,
                "analyzed": 4 if status == "running" else 9,
                "failed": int(status in ("failed", "partial")),
                "deferred": 0,
                "pending": 6 if status == "running" else 0,
                "relevant": 6,
                "archived": 4 if status == "running" else 9,
                "archive_failed": 0,
                "elapsed_seconds": 128 + index * 50,
                "started_at": (_NOW - timedelta(hours=index)).isoformat(),
                "finished_at": None if status == "running" else _NOW.isoformat(),
                "dry_run": False,
                "send_email": status == "partial",
                "email_sent": False,
                "commit_checkpoint": False,
                "checkpoint_committed": False,
                "watermark": None,
                "error": {
                    "failed": "Synthetic upstream timeout",
                    "partial": "1 of 10 update(s) failed analysis; first issue: [analysis] "
                    "update-504312: HostedAgentError: Hosted Agent request failed with HTTP 424",
                }.get(status),
                "issues": partial_issues if status == "partial" else [],
                "issues_dropped": 0,
            }
        )

    @app.get("/")
    async def root():
        return RedirectResponse("/admin")

    @app.get("/admin")
    @app.get("/archive")
    @app.get("/archive/{archive_id}")
    async def page(request: Request):
        nonce = secrets.token_urlsafe(16)
        language = request.query_params.get("lang", "en")
        if request.url.path == "/admin":
            content = render_admin_page(nonce, "SYNTHETIC PREVIEW", "operator@example.com", True)
        else:
            content = render_archive_page(
                nonce, "SYNTHETIC PREVIEW", "reader@example.com", language, True
            )
        return HTMLResponse(
            content,
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": (
                    f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                    "connect-src 'self'; font-src 'self'; "
                    "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
                ),
            },
        )

    @app.get("/api/archive/analyses")
    async def archive_list(request: Request):
        try:
            query = ArchiveQuery.model_validate(dict(request.query_params))
            offset = int(query.cursor or "0")
            if offset < 0:
                raise ValueError("Negative cursor")
        except (ValidationError, ValueError) as error:
            raise HTTPException(422, "Invalid preview query") from error
        matches = [document for document in documents if _matches(document, query)]
        items = matches[offset : offset + query.limit]
        more = offset + len(items) < len(matches)
        return {
            "items": [
                ArchiveSummary.from_document(document).model_dump(mode="json") for document in items
            ],
            "has_more": more,
            "next_cursor": str(offset + len(items)) if more else "",
            "scanned": len(items),
        }

    @app.get("/api/archive/analyses/{archive_id}")
    async def archive_detail(archive_id: str, view: str = "document"):
        document = next((item for item in documents if item.archive_id == archive_id), None)
        if not document:
            raise HTTPException(404, "Synthetic record not found")
        payload = document.model_dump(mode="json")
        if view == "report":
            payload["presentation"] = report_presentation(payload["result"])
        return payload

    @app.post("/api/preview/report-presentation")
    async def presentation_fixture(result: ArchiveAnalysisResultV1):
        return report_presentation(result.model_dump(mode="json"))

    @app.get("/api/admin/{area}")
    async def admin_data(area: str):
        if area == "status":
            groups = {
                "Runtime": {
                    "Hosted analysis": "https://contoso-ai.services.ai.azure.com/api/projects/"
                    "azbrief · agent azbrief-analysis-hosted",
                    "Specialist roster": "5 distinct agents (in Hosted Agent sandbox)",
                    "Model deployment": "gpt-6-luna",
                },
                "Access & evidence": {
                    "Entra identity": "user-assigned 3f2a…9c1d",
                    "Key Vault bindings": "kv-azbrief.vault.azure.net · API_KEY",
                    "Azure API": "Hosted Agent identity",
                },
                "Delivery & storage": {
                    "Email transport": "Logic App relay contoso-mail.azurewebsites.net",
                    "Archive storage": "https://stazbrief.blob.core.windows.net/azbrief",
                    "Checkpoint": "https://stazbrief.blob.core.windows.net/azbrief/"
                    "state/checkpoint.json",
                },
                "Scheduling": {
                    "Dispatcher": "enabled · 0 */5 * * * *",
                    "Daily schedule": "0 23 * * * (UTC)",
                    "Subscriber configuration": "3 subscribers",
                },
            }
            return {
                "ok": True,
                "ready": 12,
                "total": 12,
                "mail_test_available": True,
                "sections": [
                    {
                        "title": title,
                        "checks": [
                            {
                                "name": name,
                                "ok": True,
                                "detail": "Configured (synthetic)",
                                "action": "",
                                "value": value,
                            }
                            for name, value in names.items()
                        ],
                    }
                    for title, names in groups.items()
                ],
            }
        data = {
            "runs": runs,
            "subscribers": subscribers,
            "administrators": administrators,
            "schedules": schedules,
            "updates": [document.update.model_dump(mode="json") for document in documents[:8]],
        }
        if area not in data:
            raise HTTPException(404)
        return {area: data[area], "configuration_writable": True}

    @app.get("/api/admin/runs/{run_id}")
    async def run_detail(run_id: str):
        result = next((run for run in runs if run["run_id"] == run_id), None)
        if result is None:
            raise HTTPException(404)
        return result

    @app.post("/api/admin/diagnostics")
    async def diagnostics_preview(options: DiagnosticsRequest | None = None):
        return _synthetic_diagnostics(send_test_email=bool(options and options.send_test_email))

    @app.api_route("/api/admin/{area}", methods=["POST"])
    @app.api_route("/api/admin/{area}/{identifier:path}", methods=["PUT", "DELETE"])
    async def edit_preview(area: str, request: Request, identifier: str = ""):
        if area == "runs":
            raise HTTPException(
                409, "Synthetic preview: live analyses and email delivery are disabled."
            )
        targets = {
            "subscribers": (subscribers, "email"),
            "administrators": (administrators, "principal"),
            "schedules": (schedules, "time_utc"),
        }
        if area not in targets:
            raise HTTPException(404)
        collection, key = targets[area]
        existing = next((item for item in collection if item[key] == identifier), None)
        if existing and not existing["managed"]:
            raise HTTPException(403, "Deployment entries are immutable.")
        if request.method in {"PUT", "DELETE"} and existing is None:
            raise HTTPException(404)
        if request.method == "DELETE":
            collection.remove(existing)
            return {"deleted": True}
        data = await request.json()
        if not data.get(key):
            raise HTTPException(422, "Required value missing")
        if existing:
            collection.remove(existing)
        item = {**data, "managed": True}
        if area == "schedules":
            hour, minute = item["time_utc"].split(":")
            item.update(
                cron_expression=f"{int(minute)} {int(hour)} * * *",
                next_run_at=f"2026-09-11T{item['time_utc']}:00Z",
            )
        collection.append(item)
        return item

    return app


def main() -> None:
    """Start the disposable preview on the local interface only."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    logger.info("synthetic_web_preview", url=f"http://127.0.0.1:{args.port}", live_services=False)
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
