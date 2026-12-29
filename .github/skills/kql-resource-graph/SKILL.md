---
name: kql-resource-graph
description: 'Azure Resource Graph queries, impact groups, and large tenants in AzBrief. Use when: KQL, Resource Graph, query_resources, sample_schema, sanitize_kql, ParserFailure, InvalidQuery, impact group, resource count, 100,000 resources, 700 subscriptions, subscription name, scope filter, throttling, offline graph.'
---

# Resource Graph and impact groups

| Place | Responsibility |
|---|---|
| [`resource_graph.py`](../../../src/services/resource_graph.py) | Paging, pacing, scope, subscription names, exact totals |
| [`kql.py`](../../../src/services/kql.py) | Deterministic repair of syntax Resource Graph does not support |
| [`environment.py`](../../../src/agent/environment.py) | Profile of the whole environment, shared by all analyses for one hour |
| [`research.py`](../../../src/agent/research.py) | Tools of the researcher, `build_group()`, `render_query()` |
| [`offline_graph.py`](../../../scripts/offline_graph.py) | A small KQL engine over invented resources for tests and local runs |

## Rules

- **Totals come from the service.** `QueryResult.total` is exact, `len(rows)` is not. The distribution per subscription,
  and the distribution of the deciding columns shown to the researcher when a result is cut off, are separate
  `summarize` queries, never counted from the rows at hand.
- **A group is one kind of impact**, defined by a query, a column, and its values. The model chooses them; code runs the
  query again and counts. At most 6 groups, 5,000 stored resources each, `complete=False` beyond that.
- **Always subscription and name.** `subscriptionName` is resolved once from ARM and added to every row.
- **No single subscription.** A request without subscriptions covers everything readable, so no list of hundreds of
  subscriptions is sent. `AZBRIEF_SUBSCRIPTION_IDS` limits it.
- **Pace.** The service allows about 15 requests per 5 seconds and user. `_wait_for_slot()` keeps all parallel analyses
  below it; do not send requests around the service class.
- **A group is checked before it counts.** `ResearchSession.review()` runs the chosen groups and sends the answer back
  once when a group is empty, differs from the number the model expects, or covers only Linux or only Windows apps.
- **Scope of a recipient** is injected behind every table name, on both sides of a `join`. A query with `union` cannot be
  scoped and is refused.
- **Unknown is not "no".** `render_query()` names the columns without a value and keeps empty values in aggregated rows,
  because an app whose runtime is empty is easily left out of a retirement. Zero rows need a look at the schema before
  they mean "none".

## Where settings live

`Resources` does not hold everything. The settings of an app are the usual trap:

| Setting | Table |
|---|---|
| Plan tier of an app (`properties.sku`), runtime of Linux apps (`properties.siteConfig.linuxFxVersion`) | `Resources`, `microsoft.web/sites` |
| Runtime of Windows apps (`JavaVersion`, `NodeVersion`, `NetFrameworkVersion`), `MinTlsVersion`, `FtpsState` | `AppServiceResources`, `microsoft.web/sites/config` |
| Backup items and policies | `RecoveryServicesResources` |
| Firewall rules, Network Manager, security perimeters | `NetworkResources` |

`sample_schema` samples `Resources` and the table with the child types (`_CHILD_TABLES` in `research.py`), including paths
without a value. The instructions of the researcher contain one `join` that lists plan, runtime, and TLS version of every
app; keep it working. All types are in the
[table reference](https://learn.microsoft.com/azure/governance/resource-graph/reference/supported-tables-resources).

## Dialect

Queries start with a table. Values below `properties` are dynamic: convert them before comparing, grouping, or sorting.
`mv-expand` works for arrays, and up to three `join` or `union` per query are allowed. See the
[supported operators](https://learn.microsoft.com/azure/governance/resource-graph/concepts/query-language).

`sanitize_kql()` repairs what is always wrong and leaves comments and other string literals alone:

| Written by a model | Sent |
|---|---|
| `let`, `render`, `project-except`, `top 5` | inlined, removed, `project-away`, `take 5` |
| `extend a = tolower(id), b = split(a, '/')` | two `extend`; a column exists only after the clause that defines it |
| `kind = tostring(kind)` | `['kind'] = tostring(kind)`; `kind` is a reserved word |
| `matches regex '\d+'` | `matches regex @'\d+'`; an unknown escape needs a verbatim string |
| `join (` | `join kind=inner (`; the default flavor keeps one left row per key |

Two mistakes of a `join` return wrong numbers instead of an error, so `join_problem()` refuses them. Resource ids differ
in upper and lower case between tables, so both sides have to compute the key with `tolower()`. A column that both sides
have keeps the value of the left side, which is empty for `kind`, `sku`, or `tags` of a child resource.

Repair in `kql.py` only what is always wrong. Everything else goes back to the agent, which corrects its own query better
than a rule does. `QueryRejected` names the position of a syntax error; the exception of the SDK does not.

## Check a change

```powershell
python -m pytest tests/test_kql_sanitize.py tests/test_resource_graph.py tests/test_research.py -o "addopts=" -q
python -m scripts.test_local environment --environment enterprise
python -m scripts.test_local analyze --id 568586 --environment enterprise
```

When the offline engine lacks an operator that real queries use, or the invented resources lack a property that real ones
have, extend them after comparing with a real tenant. The engine has to refuse what the service refuses as well: a query
that works only offline hides an error that every real tenant would show.
