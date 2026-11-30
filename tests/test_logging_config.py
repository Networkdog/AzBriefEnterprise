"""Offline checks for console, DCR and Application Insights error delivery."""

import io
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
import structlog
from structlog.contextvars import bound_contextvars

from src import error_logging, logging_config
from src.agent import telemetry
from src.config import Settings
from src.error_logging import ERROR_LOGGER_NAME


@pytest.fixture
def logging_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    root = logging.getLogger()
    target = logging.getLogger(ERROR_LOGGER_NAME)
    saved_handlers, saved_level = root.handlers[:], root.level
    saved_app_level = logging.getLogger("src").level
    target_state = (target.handlers[:], target.level, target.propagate)
    structlog_state = structlog.get_config().copy()
    monkeypatch.setattr(logging_config, "_CONFIGURED", False)
    monkeypatch.setattr(error_logging, "_secret_values", ())
    monkeypatch.setattr(telemetry, "_configured", False)
    monkeypatch.setattr(telemetry, "_enabled", False)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    monkeypatch.delenv("LOG_CONSOLE_LEVEL", raising=False)
    settings = Settings(
        _env_file=None,
        azure_tenant_id="00000000-0000-0000-0000-000000000000",
        otel_enabled=False,
        applicationinsights_connection_string=None,
    )
    monkeypatch.setattr(logging_config, "get_settings", lambda: settings)
    try:
        yield settings
    finally:
        for handler in root.handlers[:]:
            if handler not in saved_handlers:
                handler.close()
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
        logging.getLogger("src").setLevel(saved_app_level)
        target.handlers[:], target.level, target.propagate = target_state
        structlog.configure(**structlog_state)


def test_console_warning_captures_the_active_exception_as_one_json_record(
    logging_state: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    console = io.StringIO()
    monkeypatch.setattr("sys.stderr", console)
    logging_config.setup_logging(file_enabled=False)
    with bound_contextvars(trace_id="trace-1", update_id="update-1"):
        try:
            raise RuntimeError("backend rejected request; password=do-not-log")
        except RuntimeError:
            structlog.get_logger("src.synthetic").warning("operation_failed")
    lines = console.getvalue().splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event["event"] == "operation_failed"
    assert event["error_type"] == "RuntimeError"
    assert "backend rejected request" in event["error_message"]
    assert "test_console_warning_captures" in event["exception"]
    assert event["trace_id"] == "trace-1"
    assert event["update_id"] == "update-1"
    assert "do-not-log" not in console.getvalue()


def test_structured_secret_fields_remain_valid_json_after_formatting(
    logging_state: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    console = io.StringIO()
    monkeypatch.setattr("sys.stderr", console)
    logging_config.setup_logging(file_enabled=False)
    structlog.get_logger("src.synthetic").error(
        "credentials_rejected", api_key="secret-api-key", password="secret-password"
    )
    event = json.loads(console.getvalue())
    assert event["api_key"] == "[REDACTED]"
    assert event["password"] == "[REDACTED]"


def test_error_export_starts_at_logging_setup_and_is_idempotent(
    logging_state: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = MagicMock(return_value=True)
    monkeypatch.setattr(telemetry, "setup_telemetry", setup)
    target = logging.getLogger(ERROR_LOGGER_NAME)
    target.propagate = False
    received: list[logging.LogRecord] = []
    sink = logging.Handler()
    sink.emit = received.append
    target.handlers[:] = [sink]
    logging_config.setup_logging(file_enabled=False)
    logging_config.setup_logging(file_enabled=False)
    try:
        raise ValueError("synthetic detailed failure")
    except ValueError:
        structlog.get_logger("src.synthetic").error(
            "operation_failed", run_id="run-1", trace_id="trace-1"
        )
    structlog.get_logger("src.synthetic").info("ordinary_success")
    logging.getLogger("azure.monitor").warning("exporter diagnostic")
    assert setup.call_count == 1
    assert len(received) == 1
    record = received[0]
    assert record.exc_info is None
    assert record.__dict__["exception.type"] == "ValueError"
    assert "test_error_export_starts" in record.__dict__["exception.stacktrace"]
    assert record.__dict__["run_id"] == "run-1"
    assert record.__dict__["trace_id"] == "trace-1"
    assert "synthetic detailed failure" in record.getMessage()


def test_real_otel_sink_receives_exception_attributes_without_network(
    logging_state: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from azure.monitor.opentelemetry.exporter.export.logs._exporter import (
        _convert_log_to_envelope,
    )
    from opentelemetry.instrumentation.logging.handler import LoggingHandler
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk._logs.export import (
        InMemoryLogRecordExporter,
        SimpleLogRecordProcessor,
    )

    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    provider = LoggerProvider(shutdown_on_exit=False)
    exporter = InMemoryLogRecordExporter()
    provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
    sink = LoggingHandler(logger_provider=provider)
    target = logging.getLogger(ERROR_LOGGER_NAME)
    target.handlers[:] = [sink]
    target.propagate = False
    monkeypatch.setattr(telemetry, "setup_telemetry", lambda _: True)
    logging_config.setup_logging(file_enabled=False)
    try:
        try:
            raise OSError("transport down")
        except OSError as exc:
            raise RuntimeError("call failed; api_key=private-value") from exc
    except RuntimeError:
        structlog.get_logger("src.synthetic").warning(
            "foundry_hosted_analysis_failed", trace_id="trace-2", update_id="update-2"
        )
    records = exporter.get_finished_logs()
    assert len(records) == 1
    record = records[0].log_record
    assert record.attributes["exception.type"] == "RuntimeError"
    assert "OSError: transport down" in record.attributes["exception.stacktrace"]
    assert record.attributes["trace_id"] == "trace-2"
    assert "private-value" not in record.body
    assert "private-value" not in str(record.attributes)
    envelope = _convert_log_to_envelope(records[0])
    assert envelope.data.base_type == "ExceptionData"
    assert envelope.data.base_data.properties["trace_id"] == "trace-2"
    assert "OSError: transport down" in envelope.data.base_data.exceptions[0].stack
    provider.shutdown()


def test_disabling_log_export_is_visible_and_does_not_attach_a_bridge(
    logging_state: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    console = io.StringIO()
    monkeypatch.setattr("sys.stderr", console)
    monkeypatch.setenv("OTEL_LOGS_EXPORTER", "None")
    monkeypatch.setattr(telemetry, "setup_telemetry", lambda _: True)
    logging_config.setup_logging(file_enabled=False)
    assert "applicationinsights_error_logs_disabled" in console.getvalue()
    assert not any(
        isinstance(handler, logging_config._ApplicationInsightsErrorHandler)
        for handler in logging.getLogger().handlers
    )


def test_stdlib_exception_formatter_does_not_capture_source_or_locals() -> None:
    formatter = logging_config._RedactingFormatter("%(message)s")
    try:
        raise RuntimeError("failed; client_secret=private-value")
    except RuntimeError:
        import sys

        record = logging.LogRecord(
            "src.synthetic", logging.ERROR, __file__, 1, "operation_failed", (), sys.exc_info()
        )
    rendered = formatter.format(record)
    assert "RuntimeError: failed" in rendered
    assert "test_stdlib_exception_formatter" in rendered
    assert "raise RuntimeError" not in rendered
    assert "private-value" not in rendered
    assert record.exc_text is None


@pytest.mark.asyncio
async def test_hosted_error_details_reach_sink_but_not_the_wire_contract(
    logging_state: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(telemetry, "setup_telemetry", lambda _: True)
    target = logging.getLogger(ERROR_LOGGER_NAME)
    target.propagate = False
    records: list[logging.LogRecord] = []
    sink = logging.Handler()
    sink.emit = records.append
    target.handlers[:] = [sink]
    logging_config.setup_logging(file_enabled=False)

    from src.agent.hosted_contract import HostedAnalysisRequest, HostedUpdate
    from src.hosted_agent import execute_request

    class BrokenAnalyzer:
        async def analyze_update(self, update, trace_id=None, scope=None):
            try:
                raise OSError("upstream connection failed; api_key=private-value")
            except OSError:
                structlog.get_logger("src.synthetic").warning("tool_failed")
                raise

    request = HostedAnalysisRequest(
        update=HostedUpdate(id="test-update", title="Synthetic update"),
        trace_id="test-trace",
    )
    response = await execute_request(request.model_dump_json(), BrokenAnalyzer())
    assert response.status == "failed"
    assert response.error == "Hosted analysis failed (OSError)"
    assert "upstream" not in response.model_dump_json()
    assert "private-value" not in response.model_dump_json()
    failures = {record.__dict__["event"]: record for record in records}
    for event in ("tool_failed", "hosted_analysis_failed"):
        record = failures[event]
        assert record.__dict__["trace_id"] == "test-trace"
        assert record.__dict__["update_id"] == "test-update"
        assert "upstream connection failed" in record.__dict__["exception.message"]
        assert "analyze_update" in record.__dict__["exception.stacktrace"]
        assert "private-value" not in record.getMessage()
