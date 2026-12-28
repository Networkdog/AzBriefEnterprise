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

- **Totals come from the service.** `QueryResult.total` is exact, `len(rows)` is not. Distribution per subscription is a
  separate `summarize` query.
- **A group is one kind of impact**, defined by a query, a column, and its values. The model chooses them; code runs the
  query again and counts. At most 6 groups, 5,000 stored resources each, `complete=False` beyond that.
- **Always subscription and name.** `subscriptionName` is resolved once from ARM and added to every row.
- **No single subscription.** A request without subscriptions covers everything readable, so no list of hundreds of
  subscriptions is sent. `AZBRIEF_SUBSCRIPTION_IDS` limits it.
- **Pace.** The service allows about 15 requests per 5 seconds and user. `_wait_for_slot()` keeps all parallel analyses
  below it; do not send requests around the service class.
- **Scope of a recipient** is injected behind the table name. Scoped queries must not contain `join` or `union`.
- A missing property means unknown. Zero rows need a look at the schema before they mean "none".

## Dialect

Queries start with a table. `let`, `render`, `project-except`, and `top` without `by` are not supported and repaired by
`sanitize_kql()`, which leaves string literals and comments alone. Values below `properties` are dynamic: convert them
before comparing, grouping, or sorting. `mv-expand` works for arrays. See the
[supported operators](https://learn.microsoft.com/azure/governance/resource-graph/concepts/query-language).

Repair in `kql.py` only what is always wrong. Everything else goes back to the agent as the service's error text; it
corrects its own query better than a rule does.

## Check a change

```powershell
python -m pytest tests/test_kql_sanitize.py tests/test_resource_graph.py tests/test_research.py -o "addopts=" -q
python -m scripts.test_local environment --environment enterprise
python -m scripts.test_local analyze --id 568586 --environment enterprise
```

When the offline engine lacks an operator that real queries use, extend it: a query that fails only there distorts the
evaluation.
