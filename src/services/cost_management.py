"""Actual cost of one subscription from Azure Cost Management."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from azure.mgmt.costmanagement import CostManagementClient
from azure.mgmt.costmanagement.models import (
    QueryAggregation,
    QueryComparisonExpression,
    QueryDataset,
    QueryDefinition,
    QueryFilter,
    QueryGrouping,
    QueryTimePeriod,
)

from src.config import get_azure_credential

CostDimension = Literal["ResourceType", "ServiceName"]


class CostManagementService:
    """Reads aggregated ActualCost; it never estimates savings or future charges."""

    def __init__(self) -> None:
        self._client: Any = None

    async def actual_cost(
        self, subscription_id: str, dimension: CostDimension, *, days: int = 30, value: str = ""
    ) -> dict[str, Any]:
        """Sum actual cost by resource type or service.

        Args:
            subscription_id: Subscription to read.
            dimension: Grouping dimension.
            days: Length of the period that ends now (1-365).
            value: Optional exact dimension value to filter on.

        Returns:
            Period, currency, and one row per dimension value, highest cost first.

        Raises:
            ValueError: The request is invalid or the response cannot be totalled safely.
        """
        if not 1 <= days <= 365:
            raise ValueError("days must be between 1 and 365")
        scope = f"/subscriptions/{UUID(subscription_id)}"
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        definition = QueryDefinition(
            type="ActualCost",
            timeframe="Custom",
            time_period=QueryTimePeriod(from_property=start, to=end),
            dataset=QueryDataset(
                granularity="None",
                aggregation={"totalCost": QueryAggregation(name="Cost", function="Sum")},
                grouping=[QueryGrouping(type="Dimension", name=dimension)],
                filter=(
                    QueryFilter(
                        dimensions=QueryComparisonExpression(
                            name=dimension, operator="In", values=[value]
                        )
                    )
                    if value
                    else None
                ),
            ),
        )
        if self._client is None:
            self._client = CostManagementClient(credential=get_azure_credential())
        result = await asyncio.to_thread(
            self._client.query.usage, scope=scope, parameters=definition
        )
        rows, currency = _parse_rows(result, dimension)
        return {
            "subscription_id": subscription_id,
            "period_days": days,
            "from": start.date().isoformat(),
            "to": end.date().isoformat(),
            "currency": currency,
            "rows": rows,
        }


def _parse_rows(result: Any, dimension: str) -> tuple[list[dict[str, Any]], str]:
    """Read named columns without mixing currencies or accepting a partial page."""
    if getattr(result, "next_link", None):
        raise ValueError("Cost query is incomplete: additional result pages are available")
    if not result.rows:
        return [], ""
    columns = {column.name.lower(): index for index, column in enumerate(result.columns)}
    cost = next(
        (columns[name] for name in ("cost", "pretaxcost", "totalcost") if name in columns), None
    )
    if cost is None or dimension.lower() not in columns or "currency" not in columns:
        raise ValueError("Cost response is missing cost, dimension, or currency columns")
    rows = []
    currencies = set()
    for row in result.rows:
        amount = Decimal(str(row[cost]))
        currency = str(row[columns["currency"]] or "").strip()
        if not amount.is_finite() or not currency:
            raise ValueError("Cost response contains an invalid amount or missing currency")
        currencies.add(currency)
        rows.append({"name": row[columns[dimension.lower()]], "cost": round(float(amount), 2)})
    if len(currencies) != 1:
        raise ValueError("Cost response contains multiple currencies; no combined total is valid")
    return sorted(rows, key=lambda row: row["cost"], reverse=True), currencies.pop()
