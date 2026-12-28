"""Shared Azure Blob Storage REST helper over httpx with Entra authentication.

Used by checkpoint, Admin configuration, and immutable Archive stores so they share
one Azure Blob URL validator, async Entra token acquisition, conditional ETag headers,
and transient error retry logic without pulling in ``azure-storage-blob``.
"""

from __future__ import annotations

import asyncio
import random
import re
import uuid
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import httpx

BLOB_API_VERSION = "2023-11-03"
STORAGE_SCOPE = "https://storage.azure.com/.default"
TRANSIENT_BLOB_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

AZURE_BLOB_HOST_SUFFIXES = (
    ".blob.core.windows.net",
    ".blob.core.usgovcloudapi.net",
    ".blob.core.chinacloudapi.cn",
    ".blob.core.cloudapi.de",
)
_STORAGE_ACCOUNT_RE = re.compile(r"^[a-z0-9]{3,24}$")
_BLOB_CONTAINER_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$")


def calculate_backoff(attempt: int, retry_after: Optional[float] = None) -> float:
    """Delay before the next try: the server's wish, or doubling seconds with jitter."""
    if retry_after is not None and retry_after > 0:
        return retry_after
    return min(2.0**attempt, 32.0) * random.uniform(1.0, 1.25)


def validate_blob_container_url(value: str) -> str:
    """Validate one Azure Storage HTTPS container URL."""
    normalized = value.strip().rstrip("/")
    parsed = urlparse(normalized)
    hostname = (parsed.hostname or "").lower()
    suffix = next(
        (candidate for candidate in AZURE_BLOB_HOST_SUFFIXES if hostname.endswith(candidate)),
        "",
    )
    account = hostname[: -len(suffix)] if suffix else ""
    container = parsed.path.lstrip("/")
    if (
        parsed.scheme != "https"
        or not suffix
        or not _STORAGE_ACCOUNT_RE.fullmatch(account)
        or not _BLOB_CONTAINER_RE.fullmatch(container)
        or "/" in container
        or parsed.username
        or parsed.password
        or parsed.port
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Blob container URL must identify one Azure Storage HTTPS container")
    return normalized


def validate_blob_object_url(value: str, *, label: str = "Blob URL") -> str:
    """Validate an HTTPS URL pointing to a blob inside an Azure Storage container."""
    normalized = value.strip()
    parsed = urlparse(normalized)
    hostname = (parsed.hostname or "").lower()
    suffix = next(
        (candidate for candidate in AZURE_BLOB_HOST_SUFFIXES if hostname.endswith(candidate)),
        "",
    )
    account = hostname[: -len(suffix)] if suffix else ""
    parts = [part for part in parsed.path.split("/") if part]
    if (
        parsed.scheme != "https"
        or not suffix
        or not _STORAGE_ACCOUNT_RE.fullmatch(account)
        or len(parts) < 2
        or not _BLOB_CONTAINER_RE.fullmatch(parts[0])
        or parsed.username
        or parsed.password
        or parsed.port
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"{label} must identify an Azure Blob over HTTPS")
    return f"https://{hostname}/{'/'.join(parts)}"


def container_url_for_blob(blob_or_container_url: str) -> str:
    """Extract the validated ``https://<account>.blob.../container`` URL."""
    parsed = urlparse(blob_or_container_url.strip())
    parts = [part for part in parsed.path.split("/") if part]
    if not parsed.scheme or not parsed.hostname or not parts:
        raise ValueError("Blob URL must contain a storage host and container segment")
    return validate_blob_container_url(f"{parsed.scheme}://{parsed.hostname}/{parts[0]}")


def sibling_blob_url(blob_url: str, sibling_name: str, *, label: str = "Blob URL") -> str:
    """Return a sibling blob URL in the same container/prefix directory as ``blob_url``."""
    validated = validate_blob_object_url(blob_url, label=label)
    parsed = urlparse(validated)
    parts = [part for part in parsed.path.split("/") if part]
    return f"https://{parsed.hostname}/{'/'.join([*parts[:-1], sibling_name])}"


class BlobHttpClient:
    """Lightweight async Azure Blob REST client authenticated via Entra ID."""

    def __init__(
        self,
        *,
        timeout_s: float = 30.0,
        credential_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._timeout_s = timeout_s
        self._credential_factory = credential_factory
        self._credential: Any = None
        self._ready_containers: set[str] = set()
        self._container_lock: Optional[asyncio.Lock] = None

    def _get_container_lock(self) -> asyncio.Lock:
        if self._container_lock is None:
            self._container_lock = asyncio.Lock()
        return self._container_lock

    async def ensure_container(self, container_url: str) -> bool:
        """Lazily create a private Blob container on first Managed Identity I/O.

        Treats ``201 Created`` and ``409 ContainerAlreadyExists`` as ready.
        Never caches ``403 Forbidden`` as ready so pre-RBAC startup or
        container-scoped RBAC degrades safely without poisoning future writes.
        """
        normalized = validate_blob_container_url(container_url)
        if normalized in self._ready_containers:
            return True
        async with self._get_container_lock():
            if normalized in self._ready_containers:
                return True
            try:
                req_headers = await self.headers()
                async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                    response = await client.put(
                        normalized,
                        headers=req_headers,
                        params={"restype": "container"},
                    )
            except Exception:
                return False
            if response.status_code in (201, 409):
                self._ready_containers.add(normalized)
                return True
            if response.status_code == 403:
                return False
            return False

    async def token(self) -> str:
        """Acquire a Storage bearer token without blocking the asyncio loop."""
        if self._credential is None:
            if self._credential_factory is not None:
                self._credential = self._credential_factory()
            else:
                from src.config import get_azure_credential

                self._credential = get_azure_credential()
        access_token = await asyncio.to_thread(self._credential.get_token, STORAGE_SCOPE)
        return str(access_token.token)

    async def headers(self, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        base = {
            "Authorization": f"Bearer {await self.token()}",
            "x-ms-version": BLOB_API_VERSION,
            "x-ms-client-request-id": str(uuid.uuid4()),
        }
        if extra:
            base.update(extra)
        return base

    async def get(
        self,
        url: str,
        *,
        params: Optional[dict[str, str]] = None,
    ) -> httpx.Response:
        headers = await self.headers()
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            if params is not None:
                return await client.get(url, headers=headers, params=params)
            return await client.get(url, headers=headers)

    async def put_block_blob(
        self,
        url: str,
        content: bytes,
        *,
        content_type: str = "application/json; charset=utf-8",
        etag: Optional[str] = None,
        create_only: bool = False,
        metadata: Optional[dict[str, str]] = None,
        max_attempts: int = 1,
    ) -> httpx.Response:
        extra: dict[str, str] = {
            "x-ms-blob-type": "BlockBlob",
            "Content-Type": content_type,
        }
        if create_only:
            extra["If-None-Match"] = "*"
        elif etag is not None:
            extra["If-Match"] = etag
        else:
            extra["If-None-Match"] = "*"
        if metadata:
            for key, value in metadata.items():
                extra[f"x-ms-meta-{key}"] = value

        for attempt in range(max(1, max_attempts)):
            req_headers = await self.headers(extra)
            try:
                async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                    response = await client.put(url, headers=req_headers, content=content)
            except httpx.RequestError:
                if attempt + 1 >= max_attempts:
                    raise
                await asyncio.sleep(calculate_backoff(attempt))
                continue
            if response.status_code == 404 and (
                response.headers.get("x-ms-error-code") == "ContainerNotFound"
                or b"ContainerNotFound" in response.content
            ):
                try:
                    created = await self.ensure_container(container_url_for_blob(url))
                except ValueError:
                    created = False
                if created:
                    req_headers = await self.headers(extra)
                    async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                        response = await client.put(url, headers=req_headers, content=content)
            if response.status_code in TRANSIENT_BLOB_STATUS_CODES and attempt + 1 < max_attempts:
                retry_after = response.headers.get("Retry-After")
                await asyncio.sleep(
                    calculate_backoff(
                        attempt,
                        retry_after=float(retry_after) if retry_after else None,
                    )
                )
                continue
            return response
        raise RuntimeError("Blob write attempts exhausted")
