"""Tests for KQL sanitization logic in src/services/kql.py."""

import pytest

from src.services.kql import join_problem, sanitize_kql

SITES = "Resources | where type =~ 'microsoft.web/sites'"
SETTINGS = "AppServiceResources | extend siteId = tolower(tostring(split(id, '/config/')[0]))"


@pytest.mark.parametrize(
    ("query", "matches"),
    [
        (f"{SETTINGS} | join kind=inner ({SITES} | project siteId = tolower(id)) on siteId", True),
        (f"{SITES} | join kind=leftouter ({SETTINGS}) on $left.id == $right.siteId", False),
        (f"{SETTINGS} | join kind=inner ({SITES} | project siteId = id) on siteId", False),
        (f"{SITES} | join kind=inner ({SETTINGS}) on id", False),
        (f"{SITES} | join kind=inner (ResourceContainers) on subscriptionId", True),
        (SITES, True),
    ],
)
def test_a_join_on_ids_needs_lower_case_on_both_sides(query, matches) -> None:
    assert (join_problem(query) == "") is matches


def test_a_join_must_not_hide_columns_behind_empty_ones() -> None:
    right = f"{SITES} | project siteId = tolower(id), kind, plan = tostring(properties.sku)"
    query = f"{SETTINGS} | join kind=inner ({right}) on siteId"
    assert "'kind' is the column of the left table" in join_problem(query)
    assert join_problem(query.replace(" | join", " | project siteId, java = 1 | join")) == ""
    renamed = query.replace(", kind,", ", appKind = tostring(kind),").replace("plan =", "tier =")
    assert join_problem(renamed) == ""


def test_a_join_without_a_kind_keeps_every_row() -> None:
    query = "Resources | join (ResourceContainers | project subscriptionId) on subscriptionId"
    assert "| join kind=inner (" in sanitize_kql(query)
    assert "kind=leftouter (" in sanitize_kql(query.replace("join (", "join kind=leftouter ("))


class TestSanitizeKql:
    """Test KQL sanitization/pre-processing."""

    def test_top_without_by_replaced(self):
        """'| top N' without ORDER BY should become '| take N'."""
        query = "Resources | where type =~ 'Microsoft.Compute/virtualMachines' | top 50"
        result = sanitize_kql(query)
        assert "| take 50" in result
        assert "| top 50" not in result

    def test_top_with_by_preserved(self):
        """'| top N by col' is valid KQL — keep it."""
        query = "Resources | top 10 by name asc"
        result = sanitize_kql(query)
        assert "| top 10 by name asc" in result

    def test_stray_top_without_pipe(self):
        """'top N' not preceded by pipe → '| take N'."""
        query = "Resources | project name top 50"
        result = sanitize_kql(query)
        assert "| take 50" in result

    def test_let_statements_removed(self):
        """let statements (unsupported in Resource Graph) are removed."""
        query = "let foo = 42;\nResources | take 10"
        result = sanitize_kql(query)
        assert "let " not in result
        assert "Resources" in result

    def test_render_removed(self):
        """render operator (unsupported) is removed."""
        query = "Resources | summarize count() by type | render barchart"
        result = sanitize_kql(query)
        assert "render" not in result

    def test_project_except_to_project_away(self):
        """project-except → project-away (Resource Graph syntax)."""
        query = "Resources | project-except name"
        result = sanitize_kql(query)
        assert "project-away" in result
        assert "project-except" not in result

    def test_kind_as_an_alias_is_quoted_and_keeps_its_name(self):
        """The service answers 'ParserFailure' to kind=, but accepts ['kind']=."""
        query = "Resources | project id, kind=tostring(kind) | where kind == 'StorageV2'"
        repaired = "Resources | project id, ['kind']=tostring(kind) | where kind == 'StorageV2'"
        assert sanitize_kql(query) == repaired
        assert sanitize_kql(repaired) == repaired
        for option in (
            "join kind=inner (Resources | where kind =~ 'app') on name",
            "union kind=outer (ResourceContainers)",
            "parse kind=regex id with '/' name",
            "mv-expand kind=array tags",
        ):
            assert sanitize_kql(f"Resources | {option}") == f"Resources | {option}"

    def test_a_column_is_used_only_after_the_extend_that_defines_it(self):
        query = "Resources | extend os=iff(kind has 'linux', 'L', 'W'), app=strcat(os, name), n=1"
        assert sanitize_kql(query).splitlines() == [
            "Resources | extend os=iff(kind has 'linux', 'L', 'W')",
            "| extend app=strcat(os, name),",
            "n=1",
        ]
        for unchanged in (
            "Resources | project name | extend name=tolower(name), key=strcat(name, 'x')",
            # sku.tier belongs to the column of the table; after a split it would be empty.
            "Resources | extend sku=tostring(sku.name), tier=tostring(sku.tier)",
        ):
            assert sanitize_kql(unchanged) == unchanged

    def test_a_comment_does_not_swallow_the_next_operator(self):
        query = "Resources\n| extend a=tolower(id), b=strcat(a, 'x') // key\n| where type =~ 'x'"
        assert sanitize_kql(query).splitlines()[-1] == "| where type =~ 'x'"

    def test_a_regular_expression_in_an_ordinary_string_becomes_verbatim(self):
        query = r"Resources | where name matches regex '^Java\|(8|11)$'"
        assert r"matches regex @'^Java\|(8|11)$'" in sanitize_kql(query)
        for valid in (r"'^Java\\|11$'", r"@'^Java\|11$'", "'plain|text'"):
            assert sanitize_kql(f"Resources | where name matches regex {valid}").endswith(valid)

    @pytest.mark.parametrize(
        "expression",
        [
            "tostring(properties.minimumTlsVersion)",
            "coalesce(tostring(properties.minimumTlsVersion), 'unknown')",
            "iff(isnull(properties.minimumTlsVersion), 'unknown', "
            "tostring(properties.minimumTlsVersion))",
            "properties.minimumTlsVersion",
        ],
    )
    def test_project_expression_and_downstream_filter_preserved(self, expression: str):
        query = f"Resources | project id, tls={expression} | where tls == 'TLS1_0'"
        assert sanitize_kql(query) == query

    def test_duplicate_pipes_cleaned(self):
        """|| or '| |' collapsed to single |."""
        query = "Resources || where type =~ 'x'"
        result = sanitize_kql(query)
        assert "||" not in result

    def test_trailing_semicolons_stripped(self):
        """Trailing semicolons removed."""
        query = "Resources | take 10;"
        result = sanitize_kql(query)
        assert not result.endswith(";")

    def test_missing_table_name_prepended(self):
        """Query starting with '|' gets 'Resources' prepended."""
        query = "| where type =~ 'Microsoft.Compute/virtualMachines'"
        result = sanitize_kql(query)
        assert result.startswith("Resources")

    def test_unsupported_table_is_not_replaced_with_resources(self):
        """Unsupported syntax must fail explicitly, not become unrelated inventory."""
        query = "datatable(a:string)['foo'] | take 1"
        assert sanitize_kql(query) == query

    @pytest.mark.parametrize(
        "query",
        [
            "Resources | project id, label='please take care' | order by id asc",
            'Resources | where tags["project name"] == "top 10" | project id',
            "Resources | where name == 'let take; | render table' | project id",
            "Resources | where name == 'can''t take this' | project id",
            r"Resources | where name == 'can\'t take this' | project id",
            "Resources // project name take 1\n| project id",
            "Resources /* | top 10 */ | project id",
            "Resources\n|    project id\n|    order by id asc",
            "Resources | mv-expand subnet=properties.subnets limit 2000 | project id, subnet",
            "Resources | project id, owner=tolower(properties.managedBy) "
            "| join kind=leftouter (Resources | project owner=tolower(id), ownerName=name) "
            "on owner | project id, ownerName",
        ],
    )
    def test_valid_exploratory_query_preserved(self, query: str):
        assert sanitize_kql(query) == query

    def test_let_inlining_does_not_replace_literal_content(self):
        query = "let tier = 'Basic'; Resources | where sku.name == tier | project note='tier'"
        result = sanitize_kql(query)
        assert "sku.name == 'Basic'" in result
        assert "note='tier'" in result

    def test_normal_query_unchanged(self):
        """Well-formed query passes through without modification."""
        query = (
            "Resources\n"
            "| where type =~ 'Microsoft.Storage/storageAccounts'\n"
            "| project name, location, sku\n"
            "| take 100"
        )
        result = sanitize_kql(query)
        # Core query structure should be preserved
        assert "Microsoft.Storage/storageAccounts" in result
        assert "| take 100" in result

    def test_let_value_inlined_no_dangling_reference(self):
        """let VALUE is inlined into references so no dangling identifier remains.

        Removing the `let` alone would leave `== minTls` as an unresolved column,
        causing the re-query to fail forever.
        """
        query = (
            "let minTls = 'TLS1_0'; Resources "
            "| where tostring(properties.minimumTlsVersion) == minTls | project name"
        )
        result = sanitize_kql(query)
        assert "let " not in result
        assert "== 'TLS1_0'" in result
        assert "minTls" not in result  # variable fully inlined, no dangling ref

    def test_missing_pipe_before_project(self):
        """A missing pipe before 'project' is inserted."""
        query = "Resources | where type =~ 'microsoft.storage/storageaccounts' project name"
        result = sanitize_kql(query)
        assert "| project name" in result

    def test_missing_pipe_before_extend(self):
        """A missing pipe before 'extend' is inserted."""
        query = "Resources | where type =~ 'microsoft.web/sites' extend foo = tolower(name)"
        result = sanitize_kql(query)
        assert "| extend foo" in result
