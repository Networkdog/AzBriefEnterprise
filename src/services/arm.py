"""Read-only access to the Azure Resource Manager REST API."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

import httpx
from structlog import get_logger

from src.config import get_azure_credential, get_settings
from src.services.shared_result import SharedResult

logger = get_logger()

ARM_ENDPOINT = "https://management.azure.com"
ARM_SCOPE = f"{ARM_ENDPOINT}/.default"
SUBSCRIPTIONS_TTL_S = 3600
_READ_PATH = re.compile(r"^/(?:subscriptions|providers)(?:/[^\s?#\\]*)?$", re.IGNORECASE)


class ArmError(RuntimeError):
    """An Azure Resource Manager request that did not succeed."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class ArmClient:
    """Issues GET requests with the workload identity; it cannot change resources."""

    def __init__(self) -> None:
        self._credential: Any = None
        self._subscriptions = SharedResult(self._list_subscriptions, SUBSCRIPTIONS_TTL_S)

    async def _headers(self) -> dict[str, str]:
        if self._credential is None:
            self._credential = get_azure_credential()
        token = await asyncio.to_thread(self._credential.get_token, ARM_SCOPE)
        return {"Authorization": f"Bearer {token.token}"}

    async def get(
        self,
        path: str,
        api_version: str,
        *,
        odata_filter: str = "",
        max_items: int = 200,
    ) -> Any:
        """Read one ARM path and follow its pages up to ``max_items``.

        Args:
            path: Absolute ARM path without host or query string.
            api_version: Value of the ``api-version`` parameter.
            odata_filter: Optional ``$filter`` expression.
            max_items: Limit for collections.

        Returns:
            The JSON object, or the list of items when the response is a collection.

        Raises:
            ArmError: The path is not readable ARM syntax or the request failed.
        """
        if not _READ_PATH.fullmatch(path) or ".." in path:
            raise ArmError("The path must start with /subscriptions/ or /providers/")
        params = {"api-version": api_version}
        if odata_filter:
            params["$filter"] = odata_filter
        headers = await self._headers()
        items: list[Any] = []
        url: Optional[str] = f"{ARM_ENDPOINT}{path}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            while url:
                try:
                    response = await client.get(url, headers=headers, params=params or None)
                except httpx.HTTPError as exc:
                    raise ArmError(f"{type(exc).__name__} while reading {path}") from exc
                if response.status_code != 200:
                    raise ArmError(
                        f"HTTP {response.status_code} for {path}: {_error_text(response)}",
                        response.status_code,
                    )
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("value"), list):
                    return payload
                items.extend(payload["value"])
                next_link = str(payload.get("nextLink") or "")
                url = (
                    next_link
                    if next_link.startswith(f"{ARM_ENDPOINT}/") and len(items) < max_items
                    else None
                )
                params = {}
        return items[:max_items]

    async def subscriptions(self) -> list[dict[str, str]]:
        """Enabled subscriptions this workload reads, limited to the configured targets."""
        return await self._subscriptions.get()

    async def _list_subscriptions(self) -> list[dict[str, str]]:
        targets = {item.casefold() for item in get_settings().target_subscriptions}
        subscriptions = [
            {
                "id": str(item["subscriptionId"]),
                "name": str(item.get("displayName") or item["subscriptionId"]),
            }
            for item in await self.get("/subscriptions", "2022-12-01", max_items=5_000)
            if str(item.get("state", "Enabled")).casefold() == "enabled"
            and (not targets or str(item["subscriptionId"]).casefold() in targets)
        ]
        logger.info("subscriptions_discovered", count=len(subscriptions))
        return subscriptions


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        return f"{error.get('code', '')}: {error.get('message', '')}"[:400]
    except (ValueError, KeyError, TypeError, AttributeError):
        return response.text[:200]
