"""Azure Resource Graph queries with pagination and a hard resource scope."""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Optional

from azure.mgmt.resourcegraph import ResourceGraphClient
from azure.mgmt.resourcegraph.models import QueryRequest, QueryRequestOptions
from structlog import get_logger

from src.agent.scope import AnalysisScope, current_analysis_scope
from src.config import get_azure_credential, get_settings
from src.services.arm import ArmClient
from src.services.kql import KQL_LITERAL, KQL_TABLE, sanitize_kql

logger = get_logger()

PAGE_SIZE = 1000
# 사용자(ID)당 5초에 약 15회까지 허용되므로 여러 분석이 함께 돌아도 넘지 않게 간격을 둔다.
_REQUESTS_PER_WINDOW = 12
_WINDOW_S = 5.0


@dataclass(frozen=True)
class QueryResult:
    """Fetched rows of one query and the exact number of rows that matched it."""

    kql: str
    rows: list[dict[str, Any]]
    total: int

    @property
    def truncated(self) -> bool:
        """Whether more rows matched than were fetched."""
        return len(self.rows) < self.total


class ResourceGraphService:
    """Runs KQL over every readable subscription or inside the bound analysis scope."""

    def __init__(self, arm: Optional[ArmClient] = None) -> None:
        self.arm = arm or ArmClient()
        self._client: Optional[ResourceGraphClient] = None
        self._sent: deque[float] = deque(maxlen=_REQUESTS_PER_WINDOW)
        self._pace = asyncio.Lock()

    async def query(self, kql: str, *, max_rows: int = PAGE_SIZE) -> QueryResult:
        """Execute one query and resolve subscription names on its rows.

        Args:
            kql: Query text.
            max_rows: Rows to fetch. ``total`` counts every match regardless of this limit.

        Raises:
            ValueError: The query cannot be restricted to the scope, or nothing is readable.
            HttpResponseError: Resource Graph rejected the query.
        """
        scope = current_analysis_scope()
        names = {item["id"].casefold(): item["name"] for item in await self.arm.subscriptions()}
        if not names:
            raise ValueError("No Azure subscription is readable by this identity")
        # 대상을 지정하지 않으면 읽을 수 있는 모든 구독이 대상이므로 목록을 보내지 않는다.
        subscriptions = list(scope.subscriptions) or get_settings().target_subscriptions or None
        if scope.management_groups:
            subscriptions = None
        kql = apply_scope(sanitize_kql(kql), scope)

        started = time.monotonic()
        if self._client is None:
            self._client = ResourceGraphClient(get_azure_credential())
        rows: list[dict[str, Any]] = []
        total = 0
        skip_token: Optional[str] = None
        while True:
            request = QueryRequest(
                query=kql,
                subscriptions=subscriptions,
                management_groups=list(scope.management_groups) or None,
                options=QueryRequestOptions(
                    result_format="objectArray",
                    top=min(PAGE_SIZE, max_rows - len(rows)),
                    skip_token=skip_token,
                ),
            )
            await self._wait_for_slot()
            response = await asyncio.to_thread(self._client.resources, request)
            page = response.data or []
            rows.extend(page)
            total = max(total, response.total_records or 0, len(rows))
            skip_token = response.skip_token or None
            if not skip_token or not page or len(rows) >= max_rows:
                break
        for row in rows:
            subscription = row.get("subscriptionId")
            if isinstance(subscription, str) and subscription:
                row["subscriptionName"] = names.get(subscription.casefold(), subscription)
        logger.info(
            "resource_graph_query_ok",
            query=kql[:300],
            rows=len(rows),
            total=total,
            scoped=scope.is_bounded,
            elapsed_s=round(time.monotonic() - started, 2),
        )
        return QueryResult(kql=kql, rows=rows, total=total)

    async def _wait_for_slot(self) -> None:
        async with self._pace:
            if len(self._sent) == _REQUESTS_PER_WINDOW:
                delay = self._sent[0] + _WINDOW_S - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
            self._sent.append(time.monotonic())


def apply_scope(kql: str, scope: AnalysisScope) -> str:
    """Inject the filters that a query request cannot express as a separate scope."""

    def quoted(values: list[str]) -> str:
        return ", ".join("'" + value.replace("'", "''") + "'" for value in values)

    predicates: list[str] = []
    if scope.management_groups and scope.subscriptions:
        predicates.append(f"subscriptionId in~ ({quoted(list(scope.subscriptions))})")
    if scope.resource_groups:
        terms: list[str] = []
        named: list[str] = []
        for item in scope.resource_groups:
            match = re.fullmatch(
                r"/subscriptions/([^/]+)/resourceGroups/([^/]+)", item, re.IGNORECASE
            )
            if match is None:
                named.append(item)
            else:
                terms.append(
                    f"(subscriptionId =~ '{match.group(1)}' and resourceGroup =~ '{match.group(2)}')"
                )
        if named:
            terms.insert(0, f"resourceGroup in~ ({quoted(named)})")
        predicates.append(f"({' or '.join(terms)})")
    if not predicates:
        return kql

    code = KQL_LITERAL.sub(lambda match: " " * len(match.group(0)), kql)
    if re.search(r"\b(?:union|join)\b", code, re.IGNORECASE):
        raise ValueError("A scoped Resource Graph query cannot contain union or join")
    table = KQL_TABLE.match(code)
    if table is None:
        raise ValueError("The query must start with a Resource Graph table name")
    return f"{kql[: table.end()]}\n| where {' and '.join(predicates)}{kql[table.end():]}"
