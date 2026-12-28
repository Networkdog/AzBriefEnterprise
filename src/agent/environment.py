"""Compact profile of how the administrator's Azure environment is built.

It has to stay readable for one subscription as well as for hundreds. Resources are therefore
summarized by configuration, and workloads by resource group in a small tenant or by
subscription in a large one, where each workload usually owns subscriptions of its own.

Collected once per run and shared by every explainer. It records configuration shapes and
workload groupings rather than bare resource counts, so the researcher knows what is worth a
closer look and the writer knows which organization the article is for.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from structlog import get_logger

from src.services.resource_graph import ResourceGraphService

logger = get_logger()

MAX_TYPES = 45
MAX_SHAPES_PER_TYPE = 5
MAX_WORKLOADS = 40
MAX_SUBSCRIPTIONS_BY_GROUP = 8
_TAG_VALUES = 4

# 구성 형상을 드러내는 속성만 유형별로 고른다. 나머지 유형은 SKU로 요약한다.
_SHAPES = {
    "microsoft.compute/virtualmachines": (
        "properties.hardwareProfile.vmSize",
        "properties.storageProfile.imageReference.offer",
        "properties.storageProfile.imageReference.sku",
    ),
    "microsoft.compute/virtualmachinescalesets": ("sku.name", "properties.orchestrationMode"),
    "microsoft.containerservice/managedclusters": (
        "properties.kubernetesVersion",
        "sku.tier",
        "properties.networkProfile.networkPlugin",
        "properties.apiServerAccessProfile.enablePrivateCluster",
    ),
    "microsoft.web/serverfarms": ("sku.name", "kind"),
    "microsoft.web/sites": ("kind", "properties.sku", "properties.publicNetworkAccess"),
    "microsoft.app/containerapps": (
        "properties.workloadProfileName",
        "properties.configuration.ingress.external",
    ),
    "microsoft.storage/storageaccounts": (
        "kind",
        "sku.name",
        "properties.minimumTlsVersion",
        "properties.publicNetworkAccess",
        "properties.allowSharedKeyAccess",
    ),
    "microsoft.sql/servers/databases": ("sku.name", "sku.tier", "properties.zoneRedundant"),
    "microsoft.dbforpostgresql/flexibleservers": (
        "properties.version",
        "sku.name",
        "properties.highAvailability.mode",
    ),
    "microsoft.dbformysql/flexibleservers": ("properties.version", "sku.name"),
    "microsoft.documentdb/databaseaccounts": (
        "kind",
        "properties.backupPolicy.type",
        "properties.publicNetworkAccess",
    ),
    "microsoft.cache/redis": ("properties.sku.name", "properties.redisVersion"),
    "microsoft.keyvault/vaults": (
        "properties.sku.name",
        "properties.enableRbacAuthorization",
        "properties.publicNetworkAccess",
    ),
    "microsoft.network/virtualnetworkgateways": (
        "properties.gatewayType",
        "properties.sku.name",
        "properties.activeActive",
    ),
    "microsoft.network/applicationgateways": ("properties.sku.tier",),
    "microsoft.network/azurefirewalls": ("properties.sku.tier",),
    "microsoft.cognitiveservices/accounts": (
        "kind",
        "sku.name",
        "properties.publicNetworkAccess",
    ),
    "microsoft.operationalinsights/workspaces": (
        "properties.sku.name",
        "properties.retentionInDays",
    ),
}


def _label(path: str) -> str:
    if path == "properties.sku":
        return "planTier"
    return "sku" if path.endswith("sku.name") else path.rsplit(".", 1)[-1]


def _shape_query() -> str:
    cases = ",\n    ".join(
        f"type =~ '{resource_type}', strcat("
        + ", '|', ".join(f"'{_label(path)}=', tostring({path})" for path in paths)
        + ")"
        for resource_type, paths in _SHAPES.items()
    )
    return (
        "Resources\n"
        f"| extend shape = case(\n    {cases},\n    strcat('sku=', tostring(sku.name)))\n"
        "| summarize resources = count() by type, shape, location\n"
        "| order by type asc, resources desc"
    )


_SUBSCRIPTION_QUERY = """Resources
| summarize resources = count(), types = make_set(type, 10) by subscriptionId
| order by resources desc"""

_GROUP_QUERY = """Resources
| summarize resources = count(), types = make_set(type, 12) by subscriptionId, resourceGroup
| order by resources desc"""

_TAG_QUERY = """ResourceContainers
| where type =~ 'microsoft.resources/subscriptions/resourcegroups'
| project subscriptionId, resourceGroup, tags"""


async def describe_environment(graph: ResourceGraphService) -> str:
    """Summarize configuration shapes and workloads of the current analysis scope.

    Returns:
        Text for the agents. A failed inventory is stated as such; it never reads as an
        empty environment.
    """
    outcomes = await asyncio.gather(
        graph.query(_shape_query(), max_rows=5_000),
        graph.query(_SUBSCRIPTION_QUERY, max_rows=5_000),
        return_exceptions=True,
    )
    for outcome in outcomes:
        if isinstance(outcome, asyncio.CancelledError):
            raise outcome
    shapes, subscriptions = outcomes
    if isinstance(shapes, BaseException) or isinstance(subscriptions, BaseException):
        error = shapes if isinstance(shapes, BaseException) else subscriptions
        logger.warning("environment_profile_failed", error=str(error)[:300])
        return (
            f"The environment inventory could not be read ({type(error).__name__}). Nothing is "
            "known about existing resources; do not treat this as an empty environment."
        )
    total = sum(int(row["resources"]) for row in subscriptions.rows)
    lines = [
        f"{total} resources in {subscriptions.total} subscription(s).",
        "",
        "Configuration by resource type (count, regions, distinguishing settings):",
        *(_describe_types(shapes.rows) or ["- No resources are visible in this scope."]),
        "",
    ]
    if subscriptions.total > MAX_SUBSCRIPTIONS_BY_GROUP:
        lines.append(
            "Largest subscriptions (id, resources, resource types). Workloads are separated by "
            "subscription, so its name tells the owner:"
        )
        lines += [
            f"- {row.get('subscriptionName')} ({row['subscriptionId']}): {row['resources']}; "
            f"{_type_names(row)}"
            for row in subscriptions.rows[:MAX_WORKLOADS]
        ]
        if subscriptions.total > MAX_WORKLOADS:
            lines.append(
                f"- and {subscriptions.total - MAX_WORKLOADS} more; find them by name in "
                "ResourceContainers where type =~ 'microsoft.resources/subscriptions'"
            )
        return "\n".join(lines)

    lines.append(
        "Subscriptions: "
        + "; ".join(
            f"{row.get('subscriptionName')} ({row['subscriptionId']})" for row in subscriptions.rows
        )
    )
    lines += ["", "Largest resource groups (resources, tags, resource types):"]
    try:
        groups, tags = await asyncio.gather(graph.query(_GROUP_QUERY), graph.query(_TAG_QUERY))
        lines += _describe_groups(groups.rows, tags.rows)
    except Exception as exc:
        logger.warning("environment_groups_failed", error=str(exc)[:300])
        lines.append("- could not be read")
    return "\n".join(lines)


def _type_names(row: dict[str, Any]) -> str:
    return ", ".join(sorted({str(item).split("/", 1)[-1] for item in row.get("types") or []}))


def _describe_types(rows: list[dict[str, Any]]) -> list[str]:
    counts: dict[str, int] = defaultdict(int)
    regions: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    shapes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        resource_type = str(row["type"]).lower()
        number = int(row["resources"])
        counts[resource_type] += number
        regions[resource_type][str(row.get("location") or "global")] += number
        settings = str(row.get("shape") or "").split("|")
        shape = " ".join(item for item in settings if not item.endswith("="))
        if shape:
            shapes[resource_type][shape] += number

    def top(values: dict[str, int], limit: int) -> str:
        ranked = sorted(values.items(), key=lambda item: (-item[1], item[0]))
        text = "; ".join(f"{name} x{number}" for name, number in ranked[:limit])
        return text + (f"; +{len(ranked) - limit} more" if len(ranked) > limit else "")

    # 구성 속성을 고른 핵심 서비스를 먼저, 그다음 개수 순으로 보여 준다.
    ordered = sorted(counts, key=lambda item: (item not in _SHAPES, -counts[item], item))
    lines = []
    for resource_type in ordered[:MAX_TYPES]:
        shape = top(shapes[resource_type], MAX_SHAPES_PER_TYPE)
        lines.append(
            f"- {resource_type}: {counts[resource_type]} in {top(regions[resource_type], 4)}"
            + (f" | {shape}" if shape else "")
        )
    if len(ordered) > MAX_TYPES:
        others = ordered[MAX_TYPES : 2 * MAX_TYPES]
        rest = ", ".join(f"{item} x{counts[item]}" for item in others)
        hidden = len(ordered) - MAX_TYPES - len(others)
        lines.append(f"- other types: {rest}" + (f", and {hidden} more types" if hidden else ""))
    return lines


def _describe_groups(groups: list[dict[str, Any]], tags: list[dict[str, Any]]) -> list[str]:
    def key(row: dict[str, Any]) -> tuple[str, str]:
        return str(row.get("subscriptionId")).lower(), str(row.get("resourceGroup")).lower()

    tags_by_group = {key(row): row.get("tags") or {} for row in tags}
    lines = []
    for row in groups[:MAX_WORKLOADS]:
        values = tags_by_group.get(key(row), {})
        labels = [
            f"{name}={value}"
            for name, value in values.items()
            if value and not str(name).lower().startswith(("hidden-", "ms-resource-usage"))
        ][:_TAG_VALUES]
        lines.append(
            f"- {row.get('subscriptionName', '')} / {row['resourceGroup']}: {row['resources']}"
            + (f"; tags {', '.join(labels)}" if labels else "")
            + f"; {_type_names(row)}"
        )
    if len(groups) > MAX_WORKLOADS:
        lines.append(f"- and {len(groups) - MAX_WORKLOADS} smaller resource groups")
    return lines
