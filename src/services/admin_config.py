"""Durable legacy settings or runtime-only scheduler state beside the checkpoint.

Managed mode retains the shared Admin configuration document. Environment-only mode ignores
that document and selects a separate execution-state document without administrator settings.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from src.services.blob_client import (
    BlobHttpClient,
    sibling_blob_url,
    validate_blob_object_url,
)

ADMIN_CONFIG_BLOB_NAME = "admin-config.json"
AUTOMATIC_RUN_STATE_BLOB_NAME = "automatic-run-state.json"

_REQUEST_TIMEOUT_S = 30
_MAX_DOCUMENT_BYTES = 256_000


class AdminConfigConflictError(Exception):
    """Another writer changed the configuration after it was read."""


class AdminConfigNotConfiguredError(RuntimeError):
    """No durable configuration backend is available."""


@dataclass(frozen=True)
class AdminConfigSnapshot:
    """One stored JSON object and the version used for conditional writes."""

    payload: dict[str, Any]
    etag: Optional[str]


def _serialize(payload: dict[str, Any]) -> bytes:
    content = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(content) > _MAX_DOCUMENT_BYTES:
        raise ValueError("admin configuration exceeds the 256 KB storage limit")
    return content


def _blob_url_from_checkpoint(checkpoint_url: str, blob_name: str = ADMIN_CONFIG_BLOB_NAME) -> str:
    return sibling_blob_url(checkpoint_url, blob_name, label="checkpoint_blob_url")


def _validate_blob_url(blob_url: str) -> str:
    return validate_blob_object_url(blob_url, label="admin_config_blob_url")


class AdminConfigStore:
    """Inert backend used when durable state is not configured."""

    @property
    def configured(self) -> bool:
        return False

    async def read(self) -> AdminConfigSnapshot:
        return AdminConfigSnapshot(payload={}, etag=None)

    async def write(self, payload: dict[str, Any], etag: Optional[str]) -> str:
        raise AdminConfigNotConfiguredError("durable Admin configuration is not configured")


class FileAdminConfigStore(AdminConfigStore):
    """Local development backend with content-hash conditional writes."""

    def __init__(self, path: str):
        self._path = Path(path)

    @property
    def configured(self) -> bool:
        return True

    async def read(self) -> AdminConfigSnapshot:
        if not self._path.exists():
            return AdminConfigSnapshot(payload={}, etag=None)
        content = self._path.read_bytes()
        try:
            payload = json.loads(content)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("stored Admin configuration is not valid UTF-8 JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("stored Admin configuration must be a JSON object")
        return AdminConfigSnapshot(payload=payload, etag=hashlib.sha256(content).hexdigest())

    async def write(self, payload: dict[str, Any], etag: Optional[str]) -> str:
        current = await self.read()
        if current.etag != etag:
            raise AdminConfigConflictError(str(self._path))
        content = _serialize(payload)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_bytes(content)
        return hashlib.sha256(content).hexdigest()


class BlobAdminConfigStore(AdminConfigStore):
    """Azure Blob backend authenticated with the control-plane managed identity."""

    def __init__(self, blob_url: str):
        self._url = blob_url
        self._blob = BlobHttpClient(timeout_s=_REQUEST_TIMEOUT_S)

    @property
    def configured(self) -> bool:
        return True

    async def read(self) -> AdminConfigSnapshot:
        response = await self._blob.get(self._url)
        if response.status_code == 404:
            return AdminConfigSnapshot(payload={}, etag=None)
        response.raise_for_status()
        if len(response.content) > _MAX_DOCUMENT_BYTES:
            raise ValueError("stored Admin configuration exceeds the 256 KB storage limit")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError("stored Admin configuration is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("stored Admin configuration must be a JSON object")
        return AdminConfigSnapshot(payload=payload, etag=response.headers.get("ETag"))

    async def write(self, payload: dict[str, Any], etag: Optional[str]) -> str:
        response = await self._blob.put_block_blob(
            self._url,
            _serialize(payload),
            etag=etag,
        )
        if response.status_code == 412:
            raise AdminConfigConflictError(self._url)
        response.raise_for_status()
        return response.headers.get("ETag", "")


def resolve_admin_config_location(settings: Any) -> tuple[str, str]:
    """Resolve where the Admin configuration (or scheduler state) document is stored.

    Args:
        settings: Application settings.

    Returns:
        A ``(kind, location)`` pair where ``kind`` is ``"blob"``, ``"file"`` or ``""`` when no
        durable backend is configured.

    Raises:
        ValueError: The configured or derived Blob URL is not a valid Azure Blob object URL.
    """
    environment_only = settings.admin_configuration_source == "environment"
    blob_name = AUTOMATIC_RUN_STATE_BLOB_NAME if environment_only else ADMIN_CONFIG_BLOB_NAME
    configured_url = (settings.admin_config_blob_url or "").strip()
    if configured_url and not environment_only:
        return "blob", _validate_blob_url(configured_url)
    checkpoint_url = (settings.checkpoint_blob_url or "").strip()
    if checkpoint_url:
        return "blob", _blob_url_from_checkpoint(checkpoint_url, blob_name)
    checkpoint_path = (settings.checkpoint_file_path or "").strip()
    if checkpoint_path:
        return "file", str(Path(checkpoint_path).with_name(blob_name))
    return "", ""


def build_admin_config_store() -> AdminConfigStore:
    """Select legacy settings or runtime-only storage beside the digest checkpoint."""
    from src.config import get_settings

    kind, location = resolve_admin_config_location(get_settings())
    if kind == "blob":
        return BlobAdminConfigStore(location)
    if kind == "file":
        return FileAdminConfigStore(location)
    return AdminConfigStore()


_store: Optional[AdminConfigStore] = None


def get_admin_config_store() -> AdminConfigStore:
    """Return the process-wide mutable configuration store."""
    global _store
    if _store is None:
        _store = build_admin_config_store()
    return _store


def reset_admin_config_store() -> None:
    """Drop the cached backend so tests can change settings safely."""
    global _store
    _store = None
