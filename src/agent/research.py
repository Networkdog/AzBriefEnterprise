"""Research step: decide which documents matter and how the environment is really configured.

One agent sees the documents and the environment together, so every query can be derived from
the conditions stated in the documentation.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from structlog import get_logger

from src.agent.documents import DocumentLibrary
from src.agent.models import (
    AffectedResource,
    ImpactGroup,
    RelevanceStatus,
    SubscriptionShare,
)
from src.services.arm import ArmClient, ArmError
from src.services.cost_management import CostManagementService
from src.services.kql import join_problem, sanitize_kql
from src.services.resource_graph import QueryResult, ResourceGraphService

logger = get_logger()

MAX_TOOL_ROUNDS = 8
MAX_DOCUMENTS_PER_READ = 5
MAX_SHOWN_SETTINGS = 4
MAX_COST_SUBSCRIPTIONS = 5
MAX_IMPACT_GROUPS = 6
MAX_STORED_RESOURCES = 5_000
LISTED_ROWS = 60
SAMPLE_ROWS = 10  # of a result whose distribution is shown as well
DISTRIBUTION_VALUES = 8
RESULT_CHARS = 12_000
_IDENTITY_COLUMNS = frozenset(
    "id name type resourceGroup subscriptionId subscriptionName location tenantId".split()
)
# Resource Graph keeps some settings under child types outside the Resources table:
# https://learn.microsoft.com/azure/governance/resource-graph/reference/supported-tables-resources
_CHILD_TABLES = {
    "microsoft.batch": "BatchResources",
    "microsoft.compute": "ComputeResources",
    "microsoft.containerservice": "AksResources",
    "microsoft.dataprotection": "RecoveryServicesResources",
    "microsoft.desktopvirtualization": "DesktopVirtualizationResources",
    "microsoft.kubernetesconfiguration": "KubernetesConfigurationResources",
    "microsoft.kusto": "KustoResources",
    "microsoft.network": "NetworkResources",
    "microsoft.recoveryservices": "RecoveryServicesResources",
    "microsoft.web": "AppServiceResources",
}
# Results that look complete although another table holds the rest: (used, not used, note).
_PARTIAL_RESULTS = (
    (
        re.compile(r"\b(?:java|node|python|php|netFramework|powerShell)Version\b", re.IGNORECASE),
        re.compile(r"linuxFxVersion", re.IGNORECASE),
        "Only Windows apps have a value in this property. The runtime of Linux apps is in "
        "Resources, properties.siteConfig.linuxFxVersion, for example Java|17 or PYTHON|3.12.",
    ),
    (
        re.compile(r"linuxFxVersion", re.IGNORECASE),
        re.compile(r"AppServiceResources", re.IGNORECASE),
        "Only Linux apps have a value in linuxFxVersion. The runtime of Windows apps is in "
        "AppServiceResources, type microsoft.web/sites/config, for example "
        "properties.JavaVersion (Java 8 is written 1.8) or properties.NetFrameworkVersion.",
    ),
)
MAX_CHILD_TYPES = 2
MAX_COUNTED_COLUMNS = 4
SAMPLED_RESOURCES = 10
_EMPTY: tuple[Any, ...] = (None, "", [], {})
_CONFIGURATION = re.compile(r"/config(?:/[^/]+)?$", re.IGNORECASE)
_TRAILING_LIMIT = re.compile(r"\|\s*(?:take|limit)\s+\d+\s*$", re.IGNORECASE)
_COLUMN = re.compile(r"^[A-Za-z_]\w*$")
_RESOURCE_TYPE = re.compile(r"^[A-Za-z][\w.]+(?:/[\w.-]+)+$")


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadDocuments(_Arguments):
    """Read pages in full."""

    ids: list[str] = Field(description="Document ids such as D2 or D41. At most 5 per call.")


class SearchDocs(_Arguments):
    """Search Microsoft Learn."""

    query: str = Field(description="Specific question or feature name, in English.")


class QueryResources(_Arguments):
    """Run a Resource Graph query."""

    purpose: str = Field(description="The question this query answers, one sentence.")
    kql: str = Field(description="Resource Graph KQL that starts with a table name.")


class SampleSchema(_Arguments):
    """Look up property paths."""

    resource_type: str = Field(description="Full type, e.g. Microsoft.Web/sites.")
    keyword: str = Field(
        description="Only show paths whose name or value contains this text. Empty shows all."
    )


class ReadArm(_Arguments):
    """Read an ARM path."""

    path: str = Field(description="Path starting with /subscriptions/ or /providers/.")
    api_version: str = Field(description="api-version to use, e.g. 2024-04-01.")
    odata_filter: str = Field(description="OData $filter expression, or an empty string.")


class RegionSupport(_Arguments):
    """Check regions of a resource type."""

    resource_type: str = Field(description="Full type, e.g. Microsoft.App/containerApps.")


class ActualCost(_Arguments):
    """Read actual cost."""

    group_by: Literal["ResourceType", "ServiceName"]
    value: str = Field(description="Exact dimension value to filter on, or an empty string.")
    days: int = Field(description="Length of the period in days, 1 to 90.")
    subscription_ids: list[str] = Field(description="One to five subscription ids to read.")


@dataclass(frozen=True)
class ToolSpec:
    """Declaration persisted in the researcher agent; the session implements it by name."""

    name: str
    arguments: type[_Arguments]
    description: str


RESEARCH_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "read_documents",
        ReadDocuments,
        "Returns the full text of catalog documents and the links found inside them. Links get "
        "their own ids, so a page behind a linked page can be read the same way.",
    ),
    ToolSpec(
        "search_docs",
        SearchDocs,
        "Searches Microsoft Learn through its MCP Server and adds the articles to the catalog. "
        "Use it when the linked pages leave a question open that decides applicability or value.",
    ),
    ToolSpec(
        "query_resources",
        QueryResources,
        "Runs KQL against Azure Resource Graph over every subscription in scope and returns "
        "rows under a query id such as Q1, with the exact number of matches and, for long "
        "results, how the values are distributed. Errors are returned as text: correct the "
        "query and call again.",
    ),
    ToolSpec(
        "sample_schema",
        SampleSchema,
        "Lists the property paths of a resource type with example values from existing "
        "resources, including the settings that Resource Graph keeps in another table. Use it "
        "before guessing a path, and when a filter returns nothing or a value is empty.",
    ),
    ToolSpec(
        "read_arm",
        ReadArm,
        "Sends a GET request to Azure Resource Manager for settings that Resource Graph does "
        "not hold, such as site configuration, diagnostic settings, SKUs or upgrade profiles.",
    ),
    ToolSpec(
        "region_support",
        RegionSupport,
        "Returns the regions where an ARM resource type can be deployed. It does not prove that "
        "a feature on top of that type has reached a region; only documentation can.",
    ),
    ToolSpec(
        "actual_cost",
        ActualCost,
        "Returns the actual cost of recent days per resource type or service. Use it only when "
        "the update changes prices, billing or a cost driver.",
    ),
)


class Finding(_Arguments):
    """One verified statement about the environment."""

    statement: str = Field(description="What was observed and what it means for this update.")
    evidence: list[str] = Field(description="Query ids (Q1) or ARM paths that show it.")


class ImpactSelection(_Arguments):
    """Resources that the update concerns in the same way."""

    label: str = Field(
        description="What happens to these resources, a short phrase in the report language."
    )
    query: str = Field(description="Id of a query that returns one row per concerned resource.")
    column: str = Field(description="Projected column that separates the kinds, or empty.")
    values: list[str] = Field(description="Values of the column in this group; empty for all.")
    resources: int = Field(
        description="How many resources this group holds according to the counts you saw."
    )


class ResearchNotes(_Arguments):
    """Answer of the researcher."""

    documents: list[str] = Field(
        description="Ids of the documents the writer needs in full, most important first."
    )
    relevance: RelevanceStatus
    findings: list[Finding]
    impact_groups: list[ImpactSelection]
    unknowns: list[str] = Field(
        description="Decision-relevant facts that could not be established, and why."
    )


@dataclass
class QueryRecord:
    """An executed query kept for the writer, the report, and grounding checks."""

    id: str
    purpose: str
    result: QueryResult
    counts: list[dict[str, Any]] = field(default_factory=list)  # exact, for truncated results


@dataclass
class ResearchSession:
    """Executes the researcher's tool calls for one update and keeps their evidence."""

    library: DocumentLibrary
    graph: ResourceGraphService
    costs: CostManagementService
    queries: dict[str, QueryRecord] = field(default_factory=dict)
    arm_reads: dict[str, str] = field(default_factory=dict)
    calls: int = 0
    failures: int = 0
    _counted: dict[tuple[str, str, tuple[str, ...]], Optional[ImpactGroup]] = field(
        default_factory=dict
    )
    _first_answer: Optional[ResearchNotes] = None

    @property
    def arm(self) -> ArmClient:
        return self.graph.arm

    async def call(self, name: str, arguments: str) -> str:
        """Run one tool call. Problems come back as text so the agent can correct them."""
        self.calls += 1
        spec = next((item for item in RESEARCH_TOOLS if item.name == name), None)
        if spec is None:
            self.failures += 1
            return f"Unknown tool '{name}'."
        run: Callable[[Any], Awaitable[str]] = getattr(self, f"_{name}")
        try:
            parsed = spec.arguments.model_validate_json(arguments or "{}")
            return await run(parsed)
        except ValidationError as exc:
            message = "; ".join(f"{error['loc']}: {error['msg']}" for error in exc.errors())
        except Exception as exc:
            message = f"{type(exc).__name__}: {str(exc)[:900]}"
        self.failures += 1
        logger.warning("research_tool_failed", tool=name, error=message[:300])
        return f"The call failed. {message}"

    async def _read_documents(self, arguments: ReadDocuments) -> str:
        requested = arguments.ids[:MAX_DOCUMENTS_PER_READ]
        documents = await self.library.read(requested)
        parts = [self.library.render(document) for document in documents]
        found = {document.id for document in documents}
        missing = [item for item in requested if self.library.resolve(item) not in found]
        if missing:
            parts.append(f"Could not be read: {', '.join(missing)}")
        return "\n\n".join(parts)

    async def _search_docs(self, arguments: SearchDocs) -> str:
        ids = await self.library.search(arguments.query)
        if not ids:
            return "No article was found."
        return "\n".join(
            f"- [{item.id}] {item.title}: {item.intro}"
            for item in (self.library.documents[document_id] for document_id in ids)
        )

    async def _query_resources(self, arguments: QueryResources) -> str:
        problem = join_problem(sanitize_kql(arguments.kql))
        if problem:
            raise ValueError(problem)
        result = await self.graph.query(arguments.kql)
        counts = await self._distribution(result) if result.truncated else []
        record = QueryRecord(f"Q{len(self.queries) + 1}", arguments.purpose, result, counts)
        self.queries[record.id] = record
        return render_query(record)

    async def _distribution(self, result: QueryResult) -> list[dict[str, Any]]:
        """Count all rows by their settings, because the fetched ones are only a part."""
        columns = [
            column
            for column in result.rows[0]
            if column not in _IDENTITY_COLUMNS
            and _COLUMN.fullmatch(column)
            and len({str(row.get(column)) for row in result.rows}) <= DISTRIBUTION_VALUES
        ][:MAX_COUNTED_COLUMNS]
        if not columns:
            return []
        keys = ", ".join(f"{column} = tostring({column})" for column in columns)
        try:
            counted = await self.graph.query(
                f"{result.kql}\n| summarize resources = count() by {keys}\n"
                "| order by resources desc"
            )
        except Exception as exc:
            logger.warning("distribution_failed", error=str(exc)[:300])
            return []
        return counted.rows

    async def _sample_schema(self, arguments: SampleSchema) -> str:
        if not _RESOURCE_TYPE.fullmatch(arguments.resource_type):
            raise ValueError("resource_type must look like Microsoft.Web/sites")
        kind = arguments.resource_type.lower()
        sources = [("Resources", kind)]
        table = _CHILD_TABLES.get(kind.split("/")[0], "")
        others: list[str] = []
        if table:
            try:
                children = await self.graph.query(
                    f"{table} | where type =~ '{kind}' or type startswith '{kind}/' "
                    "| summarize resources = count() by type | order by resources desc"
                )
                names = [str(row["type"]) for row in children.rows]
            except Exception as exc:
                logger.warning("child_types_unavailable", table=table, error=str(exc)[:300])
                names = []
            sources += [(table, name) for name in names[:MAX_CHILD_TYPES]]
            others = names[MAX_CHILD_TYPES:]
        samples = []
        for source, name in sources:
            result = await self.graph.query(
                f"{source} | where type =~ '{name}' "
                f"| project kind, sku, zones, identity, properties | limit {SAMPLED_RESOURCES}"
            )
            if result.rows:
                samples.append((f"{source}, type {name}", result.rows))
        if not samples:
            return (
                f"No {arguments.resource_type} exists in any subscription in scope. This is a "
                "complete answer, not a gap: nothing here can be connected to one either, so a "
                "change that concerns only this type does not affect the environment."
            )
        budget = RESULT_CHARS // len(samples)
        parts = [_paths(title, rows, arguments.keyword, budget) for title, rows in samples]
        if others:
            parts.append(f"{table} also holds: {', '.join(others)}")
        return "\n\n".join(parts)

    async def _read_arm(self, arguments: ReadArm) -> str:
        payload = await self.arm.get(
            arguments.path, arguments.api_version, odata_filter=arguments.odata_filter
        )
        items = payload if isinstance(payload, list) else [payload]
        lines = [json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in items]
        text = _fit(lines, "items", f"{len(items)} item(s) from {arguments.path}:")
        self.arm_reads[arguments.path] = text
        return text

    async def _region_support(self, arguments: RegionSupport) -> str:
        if not _RESOURCE_TYPE.fullmatch(arguments.resource_type):
            raise ValueError("resource_type must look like Microsoft.App/containerApps")
        namespace, kind = arguments.resource_type.split("/", 1)
        subscriptions = await self.arm.subscriptions()
        if not subscriptions:
            raise ArmError("No subscription is readable")
        provider = await self.arm.get(
            f"/subscriptions/{subscriptions[0]['id']}/providers/{namespace}", "2021-04-01"
        )
        for entry in provider.get("resourceTypes") or []:
            if str(entry.get("resourceType", "")).casefold() == kind.casefold():
                regions = ", ".join(entry.get("locations") or []) or "global"
                return f"{arguments.resource_type} can be deployed in: {regions}"
        return f"{namespace} has no resource type '{kind}'."

    async def _actual_cost(self, arguments: ActualCost) -> str:
        lines = []
        wanted = {item.casefold() for item in arguments.subscription_ids[:MAX_COST_SUBSCRIPTIONS]}
        chosen = [
            item for item in await self.arm.subscriptions() if item["id"].casefold() in wanted
        ]
        if not chosen:
            raise ValueError("subscription_ids must contain ids of readable subscriptions")
        for subscription in chosen:
            cost = await self.costs.actual_cost(
                subscription["id"],
                arguments.group_by,
                days=max(1, min(arguments.days, 90)),
                value=arguments.value,
            )
            rows = ", ".join(f"{row['name']} {row['cost']}" for row in cost["rows"][:15])
            lines.append(
                f"{subscription['name']} {cost['from']} to {cost['to']}: "
                + (f"{rows} ({cost['currency']})" if rows else "no cost data was returned")
            )
        return "\n".join(lines)

    async def review(self, answer: str) -> str:
        """Say what the researcher has to correct, or return an empty string.

        A selection that matches nothing and a group that covers half of the apps are easy to
        miss, and the article would then report too few affected resources.
        """
        try:
            notes = ResearchNotes.model_validate_json(answer)
        except ValidationError:
            return ""
        self._first_answer = notes
        problems = []
        if not notes.impact_groups and notes.relevance in (
            RelevanceStatus.RELEVANT,
            RelevanceStatus.OPPORTUNITY,
        ):
            problems.append(
                f"The relevance is {notes.relevance.value}, but no impact group names the "
                "resources. Name them, or answer not_relevant when no existing resource is "
                "concerned."
            )
        for choice in notes.impact_groups[:MAX_IMPACT_GROUPS]:
            group = await self._count(choice)
            if group is None:
                problems.append(
                    f"Impact group '{choice.label}' contains no resource. It needs a query that "
                    f"returns one row per concerned resource; check {choice.query or 'the query'}, "
                    "the column, and its values."
                )
            elif abs(group.resource_count - choice.resources) > group.resource_count * 0.01:
                problems.append(
                    f"Impact group '{choice.label}' contains {group.resource_count} resources, not "
                    f"{choice.resources}. Correct the query if it leaves out or adds resources, "
                    "otherwise the number."
                )
        chosen = [self.queries.get(choice.query) for choice in notes.impact_groups]
        kql = "\n".join(record.result.kql for record in chosen if record is not None)
        problems += [
            f"The impact groups cover only part of the apps. {note} Add the others, unless a query "
            "shows that none of them is concerned."
            for used, missing, note in _PARTIAL_RESULTS
            if used.search(kql) and not missing.search(kql)
        ]
        if not problems:
            return ""
        logger.info("research_correction_requested", problems=problems)
        listed = "\n".join(f"- {problem}" for problem in problems)
        return (
            f"Your answer cannot be used yet:\n{listed}\n"
            "Correct it, with further tool calls where needed, and return the complete answer again."
        )

    async def impact_groups(self, notes: ResearchNotes) -> list[ImpactGroup]:
        """Resolve the researcher's selections into groups with exact counts.

        A selection that cannot be counted is added to the unknowns, so the article mentions it.
        """
        choices = notes.impact_groups[:MAX_IMPACT_GROUPS]
        found = [(choice, await self._count(choice)) for choice in choices]
        if choices and not any(group for _, group in found) and self._first_answer is not None:
            # 고친 답이 개별 리소스로 이어지지 않으면 처음 답에서 셀 수 있던 묶음을 쓴다.
            choices = self._first_answer.impact_groups[:MAX_IMPACT_GROUPS]
            found = [(choice, await self._count(choice)) for choice in choices]
        groups: list[ImpactGroup] = []
        for choice, group in found:
            if group is None:
                notes.unknowns.append(f"Which resources are concerned: {choice.label}")
                continue
            changes = {"id": f"G{len(groups) + 1}", "label": choice.label.strip()}
            groups.append(group.model_copy(update=changes))
        return groups

    async def _count(self, choice: ImpactSelection) -> Optional[ImpactGroup]:
        """Resources of one selection, or None when it does not lead to individual resources."""
        key = (choice.query, choice.column, tuple(choice.values))
        if key not in self._counted:
            record = self.queries.get(choice.query)
            group = None
            if record is not None:
                kql = group_query(record.result.kql, choice.column, choice.values)
                complete = not record.result.truncated and kql == record.result.kql
                try:
                    result = record.result if complete else await self.graph.query(kql)
                    group = await build_group(self.graph, choice.query, choice.label, result)
                except Exception as exc:
                    logger.warning("impact_group_failed", label=choice.label, error=str(exc)[:300])
            self._counted[key] = group
        return self._counted[key]

    def cited_queries(self, notes: ResearchNotes) -> list[QueryRecord]:
        """Queries behind the findings and impact groups, in execution order."""
        cited = {choice.query for choice in notes.impact_groups}
        for finding in notes.findings:
            cited.update(finding.evidence)
        return [record for key, record in self.queries.items() if key in cited]


def group_query(kql: str, column: str, values: list[str]) -> str:
    """Narrow a query to the rows of one impact group."""
    kql = _TRAILING_LIMIT.sub("", kql).rstrip()
    if not values or not _COLUMN.fullmatch(column):
        return kql
    quoted = ", ".join("'" + value.replace("'", "''") + "'" for value in values)
    return f"{kql}\n| where tostring({column}) in~ ({quoted})"


async def build_group(
    graph: ResourceGraphService, group_id: str, label: str, result: QueryResult
) -> Optional[ImpactGroup]:
    """Count a group per subscription and keep as many of its resources as a report stores.

    Args:
        graph: Service that runs the follow-up queries of a large group.
        group_id: Id used by the writer.
        label: Kind of impact in the report language.
        result: First page of the group's rows.

    Returns:
        The group, or None when the rows are not individual resources.
    """
    if not result.rows or not result.rows[0].get("name"):
        return None
    rows = result.rows
    names: dict[str, str] = {}
    counts: Counter[str] = Counter()
    if result.truncated:
        # 큰 묶음의 구독별 개수는 행을 모두 내려받지 않고 Resource Graph에서 집계한다.
        summary = await graph.query(
            f"{result.kql}\n| summarize resources = count() by subscriptionId"
        )
        rows = (await graph.query(result.kql, max_rows=MAX_STORED_RESOURCES)).rows
        for row in summary.rows:
            counts[str(row.get("subscriptionId") or "")] = int(row["resources"])
            names[str(row.get("subscriptionId") or "")] = str(row.get("subscriptionName") or "")
    else:
        for row in rows:
            key = str(row.get("subscriptionId") or "")
            counts[key] += 1
            names[key] = str(row.get("subscriptionName") or "")
    resources = sorted(
        (_resource(row) for row in rows),
        key=lambda item: (item.subscription_name.casefold(), item.name.casefold()),
    )
    return ImpactGroup(
        id=group_id,
        label=label.strip(),
        resource_count=result.total,
        subscription_count=len([key for key in counts if key]),
        subscriptions=[
            SubscriptionShare(id=key, name=names.get(key) or key, resources=number)
            for key, number in sorted(counts.items(), key=lambda item: (-item[1], names[item[0]]))
            if key
        ],
        resources=resources,
        complete=len(resources) >= result.total,
        kql=result.kql,
    )


def _resource(row: dict[str, Any]) -> AffectedResource:
    settings = {
        key: str(value).lower() if isinstance(value, bool) else str(value)[:80]
        for key, value in row.items()
        if key not in _IDENTITY_COLUMNS and isinstance(value, (str, int, float)) and value != ""
    }
    resource_id, resource_type = str(row.get("id") or ""), str(row.get("type") or "")
    if resource_type.casefold().endswith("/config"):
        # 설정 행의 ID로는 포털이 열리지 않으므로 그 설정을 가진 앱을 가리킨다.
        resource_id = _CONFIGURATION.sub("", resource_id)
        resource_type = _CONFIGURATION.sub("", resource_type)
    return AffectedResource(
        id=resource_id,
        name=str(row.get("name") or ""),
        type=resource_type,
        resource_group=str(row.get("resourceGroup") or ""),
        subscription_id=str(row.get("subscriptionId") or ""),
        subscription_name=str(row.get("subscriptionName") or ""),
        location=str(row.get("location") or ""),
        settings=dict(list(settings.items())[:MAX_SHOWN_SETTINGS]),
    )


def render_query(record: QueryRecord) -> str:
    """Rows as compact JSON lines, preceded by value distributions when there are many."""
    result = record.result
    header = f"[{record.id}] {result.total} row(s)"
    if not result.rows:
        return (
            f"{header} in all subscriptions in scope. The query is valid: a filter on the type "
            "alone means that no such resource exists and nothing is connected to one. Check the "
            "path and value of a filter on a property with sample_schema before concluding that "
            "nothing matches."
        )
    parts = [f"{header}:"]
    parts += [
        f"Note: {note}"
        for used, missing, note in _PARTIAL_RESULTS
        if used.search(result.kql) and not missing.search(result.kql)
    ]
    listed = SAMPLE_ROWS if record.counts else LISTED_ROWS
    if record.counts:
        parts.append(f"Exact distribution over all {result.total} rows:")
        parts += [
            json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str)
            for row in record.counts[:LISTED_ROWS]
        ]
        parts.append(f"First {listed} rows:")
    elif result.total > LISTED_ROWS:
        basis = "all rows" if not result.truncated else f"only the first {len(result.rows)} rows"
        parts.append(f"Distribution over {basis}:")
        parts += _distributions(result.rows)
        parts.append(f"First {LISTED_ROWS} rows:")
    individual = "name" in result.rows[0]
    if individual:
        parts += _missing_values(result.rows)
    lines = []
    for row in result.rows[:listed]:
        # 집계 행에서는 빈 값도 하나의 묶음이므로 그대로 보여 준다.
        shown = {
            key: value
            for key, value in row.items()
            if key not in ("id", "subscriptionId") and not (individual and value in _EMPTY)
        }
        lines.append(json.dumps(shown, ensure_ascii=False, separators=(",", ":"), default=str))
    return _fit(lines, "rows", "\n".join(parts), total=result.total)


def _missing_values(rows: list[dict[str, Any]]) -> list[str]:
    """Say which columns are empty, because the listed rows leave empty values out."""
    counts = {
        column: sum(row.get(column) in _EMPTY for row in rows)
        for column in rows[0]
        if column not in _IDENTITY_COLUMNS
    }
    found = [
        f"{column} in {'every row' if number == len(rows) else f'{number} of {len(rows)} rows'}"
        for column, number in counts.items()
        if number
    ]
    return [f"No value: {', '.join(found)}."] if found else []


def _distributions(rows: list[dict[str, Any]]) -> list[str]:
    """Value counts of every column that has few enough values to be a setting."""
    lines = []
    for column in rows[0]:
        if column in ("id", "name", "subscriptionId"):
            continue
        values = Counter(
            "(empty)" if row.get(column) in _EMPTY else str(row.get(column))
            for row in rows
            if not isinstance(row.get(column), (dict, list))
        )
        if not values or (len(values) > len(rows) / 2 and len(values) > DISTRIBUTION_VALUES):
            continue
        top = ", ".join(
            f"{value} x{number}" for value, number in values.most_common(DISTRIBUTION_VALUES)
        )
        rest = len(values) - DISTRIBUTION_VALUES
        lines.append(f"- {column}: {top}" + (f", {rest} more values" if rest > 0 else ""))
    return lines


def _paths(title: str, rows: list[dict[str, Any]], keyword: str, budget: int) -> str:
    """Property paths of sampled rows with example values; paths without a value come last."""
    paths: dict[str, list[str]] = {}
    for row in rows:
        _flatten("", row, paths)
    wanted = {
        path: values
        for path, values in sorted(paths.items())
        if keyword.casefold() in " ".join([path, *values]).casefold()
    }
    header = f"{title}, sampled from {len(rows)} resources and not exhaustive:"
    if not wanted:
        return f"{header}\nNo path contains '{keyword}'; {len(paths)} others exist."
    lines = [f"{path}: {', '.join(values)}" for path, values in wanted.items() if values]
    empty: dict[str, list[str]] = {}
    for path, values in wanted.items():
        if not values:
            parent, _, name = path.rpartition(".")
            empty.setdefault(parent, []).append(name)
    lines += [
        f"Without a value in the sample: {parent + ': ' if parent else ''}{', '.join(names)}"
        for parent, names in empty.items()
    ]
    return _fit(lines, "paths", header, budget=budget)


def _fit(
    lines: list[str], unit: str, header: str, total: int = 0, budget: int = RESULT_CHARS
) -> str:
    """Keep whole lines within the result budget and say what is missing."""
    total = max(total, len(lines))
    kept: list[str] = []
    used = 0
    for line in lines:
        if used + len(line) > budget and kept:
            break
        kept.append(line[:budget])
        used += len(line) + 1
    text = "\n".join([header, *kept])
    if len(kept) < total:
        text += (
            f"\n[{len(kept)} of {total} {unit} shown. The others exist; filter or summarize to "
            "inspect them and do not read this list as complete.]"
        )
    return text


def _flatten(path: str, value: Any, paths: dict[str, list[str]], depth: int = 0) -> None:
    if len(paths) > 400 or depth > 7:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            # 관리 ID처럼 리소스 ID가 키인 항목은 앱마다 경로가 달라지지 않게 합친다.
            name = "*" if str(key).startswith("/") else str(key)
            _flatten(f"{path}.{name}" if path else name, item, paths, depth + 1)
    elif isinstance(value, list):
        for item in value[:3]:
            _flatten(f"{path}[]", item, paths, depth + 1)
    else:
        examples = paths.setdefault(path, [])
        text = "" if value is None else str(value)[:80]
        if text and text not in examples and len(examples) < 3:
            examples.append(text)


def research_request(
    *,
    announcement: str,
    library: DocumentLibrary,
    environment: str,
    organization: str,
    language: str,
    today: str,
) -> str:
    """Assemble the request for the researcher."""
    linked = "\n\n".join(library.render(item) for item in library.linked_documents())
    gaps = "\n".join(f"- {gap}" for gap in library.gaps)
    sections: list[tuple[str, Optional[str]]] = [
        ("Report language", language),
        ("Today", today),
        ("Azure Update", announcement),
        ("Documents linked from the announcement", linked or "None could be read."),
        ("Pages that could not be read", gaps or None),
        ("Catalog of further documents", library.catalog() or "Empty. Use search_docs."),
        ("Organization", organization or None),
        ("Environment profile", environment),
    ]
    return "\n\n".join(f"## {title}\n{text}" for title, text in sections if text)
