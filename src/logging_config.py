"""Centralized logging configuration for AzBrief.

All entry points (test_local.py, main.py, scheduler.py, hosted_agent.py) call
``setup_logging()`` once at startup. Structured JSON logs go to stderr (captured
natively by App Service diagnosticSettings / Foundry telemetry) with secret
redaction and optional Application Insights OpenTelemetry error forwarding.
"""

import copy
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Optional

import structlog
from structlog import get_logger as _structlog_get_logger

from src.config import get_settings
from src.error_logging import (
    ERROR_LOGGER_NAME,
    configure_redaction,
    enrich_error_event,
    exception_fields,
    log_path,
    redact_fields,
    redact_text,
)

logger = logging.getLogger(__name__)

_THIRD_PARTY_LOGGERS = (
    "httpx",
    "httpcore",
    "httpx2",
    "httpcore2",
    "azure",
    "openai",
    "urllib3",
    "msal",
    "msal.token_cache",
    "msal.authority",
    "msal.application",
    "msal.telemetry",
)

_CONFIGURED = False


class _RedactingFormatter(logging.Formatter):
    def formatException(
        self,
        exc_info: tuple[type[BaseException] | None, BaseException | None, TracebackType | None],
    ) -> str:
        return str(exception_fields(exc_info[1])["exception"]) if exc_info[1] is not None else ""

    def format(self, record: logging.LogRecord) -> str:
        safe_record = copy.copy(record)
        message = record.getMessage()
        try:
            event = json.loads(message)
        except (json.JSONDecodeError, ValueError):
            event = None
        safe_record.msg = (
            json.dumps(redact_fields(event), ensure_ascii=False)
            if isinstance(event, dict)
            else redact_text(message)
        )
        safe_record.args = ()
        safe_record.exc_text = None
        safe_record.stack_info = None
        return super().format(safe_record)


def _export_failure(event: str, exc: Exception, **fields: Any) -> None:
    logger.warning(
        json.dumps(
            redact_fields({"event": event, **fields, **exception_fields(exc)}),
            ensure_ascii=False,
        ),
        extra={"_skip_cloud_export": True},
    )


def _is_application_record(record: logging.LogRecord) -> bool:
    return not getattr(record, "_skip_cloud_export", False) and (
        record.name in ("__main__", "src") or record.name.startswith(("src.", "scripts."))
    )


class _ApplicationInsightsErrorHandler(logging.Handler):
    """Forward only application warnings/errors to the isolated OTel logger."""

    def emit(self, record: logging.LogRecord) -> None:
        if not _is_application_record(record):
            return
        try:
            message = record.getMessage()
            try:
                event = json.loads(message)
            except (json.JSONDecodeError, ValueError):
                event = {"event": message}
            if not isinstance(event, dict):
                event = {"event": message}
            if record.exc_info and record.exc_info[1] is not None:
                event.update(exception_fields(record.exc_info[1]))
            event = redact_fields(event)
            extra = {
                key: value
                for key, value in event.items()
                if key
                in {
                    "event",
                    "trace_id",
                    "run_id",
                    "update_id",
                    "task_id",
                    "operation",
                    "phase",
                    "agent_role",
                    "agent_name",
                    "response_id",
                    "status_code",
                    "service_error_code",
                    "request_id",
                    "http_request_id",
                    "error_type",
                    "error_message",
                    "error",
                    "stage",
                    "reason",
                    "recipient",
                    "week_range",
                    "issue_count",
                    "elapsed_s",
                }
                and isinstance(value, (str, bool, int, float))
            }
            extra["source_logger"] = record.name
            if event.get("error_type"):
                extra["exception.type"] = event["error_type"]
                extra["exception.message"] = event.get("error_message", "")
                if event.get("exception"):
                    extra["exception.stacktrace"] = event["exception"]
            target = logging.getLogger(ERROR_LOGGER_NAME)
            forwarded = target.makeRecord(
                ERROR_LOGGER_NAME,
                record.levelno,
                log_path(record.pathname),
                record.lineno,
                json.dumps(event, ensure_ascii=False),
                (),
                None,
                func=record.funcName,
                extra=extra,
            )
            forwarded.created = record.created
            target.handle(forwarded)
        except Exception as exc:
            _export_failure("applicationinsights_log_failed", exc)


def setup_logging(
    *,
    console_level: Optional[str] = None,
    file_enabled: Optional[bool] = None,
    file_dir: Optional[str] = None,
) -> Optional[Path]:
    """Initialize the centralized logging system (idempotent)."""
    global _CONFIGURED
    if _CONFIGURED:
        return None
    _CONFIGURED = True

    settings = get_settings()
    configure_redaction(settings.model_dump())

    app_level_str = os.environ.get("LOG_LEVEL", settings.log_level).upper()
    app_level = getattr(logging, app_level_str, logging.INFO)

    console_level_str = (
        console_level or os.environ.get("LOG_CONSOLE_LEVEL", app_level_str)
    ).upper()
    console_log_level = getattr(logging, console_level_str, app_level)

    if file_enabled is None:
        file_enabled = os.environ.get("LOG_FILE_ENABLED", "true").lower() == "true"

    if file_dir is None:
        file_dir = os.environ.get("LOG_FILE_DIR", "logs")

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers.clear()

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(console_log_level)
    console.setFormatter(_RedactingFormatter("%(message)s"))
    root.addHandler(console)

    log_file_path: Optional[Path] = None
    if file_enabled:
        log_dir = Path(file_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file_path = log_dir / f"azbrief_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

        file_handler = logging.FileHandler(log_file_path, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            _RedactingFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root.addHandler(file_handler)

    for name in _THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    logging.getLogger("src").setLevel(app_level)

    structlog.configure(
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            enrich_error_event,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
    )

    from src.agent.telemetry import setup_telemetry

    if setup_telemetry(settings):
        if os.environ.get("OTEL_LOGS_EXPORTER", "").strip().lower() == "none":
            _structlog_get_logger(__name__).warning("applicationinsights_error_logs_disabled")
        else:
            root.addHandler(_ApplicationInsightsErrorHandler(level=logging.WARNING))

    return log_file_path
