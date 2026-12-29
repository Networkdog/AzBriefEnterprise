"""Deterministic Resource Graph KQL normalization shared by queries and scope filters."""

from __future__ import annotations

import re
from typing import Optional

KQL_LITERAL = re.compile(
    r"//[^\r\n]*|/\*.*?\*/|'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"",
    re.DOTALL,
)
KQL_TABLE = re.compile(
    r"^\s*(Resources|ResourceContainers|ResourceChanges|ResourceContainerChanges|"
    r"HealthResourceChanges|[A-Za-z][A-Za-z0-9_]*resources)\b",
    re.IGNORECASE,
)
_RE_FENCE_START = re.compile(r"^```(?:kql|kusto)?\s*\n?", re.IGNORECASE)
_RE_FENCE_END = re.compile(r"\n?```\s*$")
_RE_TOP_WITHOUT_BY = re.compile(r"\|\s*top\s+(\d+)\b(?!\s+by\b)", re.IGNORECASE)
_RE_STRAY_TOP = re.compile(r"(?<=[^\s|])\s+top\s+(\d+)\b(?!\s+by\b)", re.IGNORECASE)
_RE_PROJECT_EXCEPT = re.compile(r"\bproject-except\b", re.IGNORECASE)
_RE_LET_STATEMENT = re.compile(r"^\s*let\s+\w+\s*=.*?;\s*\n?", re.MULTILINE)
_RE_LET_DECL = re.compile(r"^\s*let\s+(\w+)\s*=\s*(.*?);", re.MULTILINE)
_RE_RENDER = re.compile(r"\|\s*render\s+\w+", re.IGNORECASE)
_RE_MISSING_PIPE = re.compile(
    r"(?<=[^\s|])\s+(order by|summarize|take|project|extend|mv-expand|distinct)\s",
    re.IGNORECASE,
)
_RE_DUPLICATE_PIPES = re.compile(r"\|\s*\|")
_RE_JOIN_WITHOUT_KIND = re.compile(r"\|\s*join\s*\(", re.IGNORECASE)
_RE_KIND_OPTION = re.compile(r"\b(join|union|parse|mv-expand)\s+kind\b", re.IGNORECASE)
_RE_KIND_ALIAS = re.compile(
    r"(?<!join )(?<!union )(?<!parse )(?<!mv-expand )(?<![\w.$'\[])kind(\s*=)(?![=~])",
    re.IGNORECASE,
)
# Escapes of a regular expression, which are invalid in an ordinary KQL string.
_RE_REGEX_ESCAPE = re.compile(r"\\[|.dDwWsSbB(){}\[\]$^+*?/-]")
_RE_EXTEND = re.compile(r"\bextend\s+", re.IGNORECASE)
_RE_ASSIGNMENT = re.compile(r"\s*(\w+)\s*=(?![=~])\s*(.*)", re.DOTALL)
_RE_JOIN = re.compile(r"\|\s*join\s+kind\s*=\s*\w+\s*\(", re.IGNORECASE)
_RE_PROJECT = re.compile(r"\|\s*project\s+", re.IGNORECASE)
# Columns that every table has but that only Resources fills.
_OFTEN_EMPTY = ("kind", "sku", "plan", "tags", "identity", "zones")
_COLUMNS = {*_OFTEN_EMPTY, "id", "name", "type", "tenantId", "location", "resourceGroup"}
_COLUMNS |= {"subscriptionId", "managedBy", "properties", "extendedLocation"}
_RE_JOIN_KEYS = re.compile(
    r"\)\s*on\s+(?:\$left\.(?P<left>\w+)\s*==\s*\$right\.(?P<right>\w+)|(?P<both>\w+))",
    re.IGNORECASE,
)


def sanitize_kql(query: str) -> str:
    """Repair common LLM-generated syntax errors before a query is executed.

    Args:
        query: Raw KQL query string (potentially from LLM)

    Returns:
        Sanitized KQL query
    """
    query = _RE_FENCE_END.sub("", _RE_FENCE_START.sub("", query.strip()))
    prefix = "__azbrief_kql_literal_"
    while prefix in query:
        prefix = "_" + prefix
    literals: dict[str, str] = {}

    def protect_literal(match: re.Match) -> str:
        token = f"{prefix}{len(literals)}__"
        literal = match.group(0)
        verbatim = match.string[: match.start()].endswith("@")
        if (
            literal[0] in "'\""
            and not verbatim
            and "\\\\" not in literal
            and _RE_REGEX_ESCAPE.search(literal)
        ):
            literal = f"@{literal}"
        literals[token] = literal
        return token

    query = KQL_LITERAL.sub(protect_literal, query)

    # Fix '| top N' without 'by' clause → '| take N'
    query = _RE_TOP_WITHOUT_BY.sub(r"| take \1", query)

    # Fix stray 'top N' not preceded by pipe → '| take N'
    query = _RE_STRAY_TOP.sub(r" | take \1", query)

    # Fix 'project-except' (not supported in Resource Graph) → 'project-away'
    query = _RE_PROJECT_EXCEPT.sub("project-away", query)

    # Fix 'let' statements (not supported in Resource Graph).
    # Inline each `let NAME = VALUE;` into later NAME references BEFORE removing
    # the declaration. Removing the let alone leaves NAME as a dangling
    # identifier, so the re-query fails again ("Failed to resolve ... 'NAME'").
    let_decls = _RE_LET_DECL.findall(query)
    if let_decls:
        query = _RE_LET_STATEMENT.sub("", query)
        for _name, _value in let_decls:
            query = re.sub(rf"\b{re.escape(_name)}\b", lambda _m, _v=_value: _v, query)

    # Fix missing table name — query must start with a table reference
    if query.lstrip().startswith("|"):
        query = "Resources\n" + query

    # Fix 'render' operator (not supported in Resource Graph)
    query = _RE_RENDER.sub("", query)

    # Fix missing pipe before operators (order by, summarize, etc.)
    query = _RE_MISSING_PIPE.sub(r" | \1 ", query)

    # Remove duplicate pipes (|| or | |)
    query = _RE_DUPLICATE_PIPES.sub("|", query)

    # The default flavor of join keeps one left row per key, which silently lowers counts
    query = _RE_JOIN_WITHOUT_KIND.sub("| join kind=inner (", query)

    # 'kind' cannot be an alias; the service only answers "ParserFailure"
    query = _RE_KIND_ALIAS.sub(r"['kind']\1", _RE_KIND_OPTION.sub(r"\1 kind", query))

    # A column can be used only after the extend that defines it
    query = _split_extends(query)

    # Strip trailing semicolons
    query = query.rstrip("; \n")

    for token, literal in literals.items():
        query = query.replace(token, literal)

    return query.strip()


def _clause_end(query: str, start: int, *, stop_at_pipe: bool = True) -> int:
    """Position of the pipe or closing parenthesis that ends the text beginning at start."""
    depth = 0
    for position in range(start, len(query)):
        character = query[position]
        if character in "([{":
            depth += 1
        elif character in ")]}":
            if depth == 0:
                return position
            depth -= 1
        elif character == "|" and depth == 0 and stop_at_pipe:
            return position
    return len(query)


def _items(clause: str) -> list[str]:
    """Split a clause at its top-level commas."""
    items, depth, start = [], 0, 0
    for position, character in enumerate(clause):
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        elif character == "," and depth == 0:
            items.append(clause[start:position])
            start = position + 1
    return [*items, clause[start:]]


def _split_extends(query: str) -> str:
    """Move an expression that uses a column of the same extend into an extend of its own."""
    parts, position = [], 0
    for match in _RE_EXTEND.finditer(query):
        end = _clause_end(query, match.end())
        groups: list[list[str]] = [[]]
        names: list[str] = []
        for item in _items(query[match.end() : end]):
            assignment = _RE_ASSIGNMENT.fullmatch(item)
            if assignment and any(
                re.search(rf"(?<![\w.]){name}\b", assignment[2]) for name in names
            ):
                groups.append([])
                names = []
            groups[-1].append(item.strip())
            # 테이블에 있거나 앞에서 정의한 이름이면 그 열을 가리키는 올바른 표현이므로 나누지 않는다.
            if (
                assignment
                and assignment[1] not in _COLUMNS
                and not re.search(rf"\b{assignment[1]}\b", query[: match.start()])
            ):
                names.append(assignment[1])
        if len(groups) > 1:
            # A comment ends with its line, so everything goes on a line of its own.
            clauses = "\n| extend ".join(",\n".join(group) for group in groups)
            parts += [query[position : match.end()], clauses, "\n"]
            position = end
    return "".join([*parts, query[position:]])


def join_problem(query: str) -> str:
    """Say why a join returns wrong rows without an error, or return an empty string.

    Resource ids are written with different upper and lower case in different places, so a join
    needs a key that both sides lowered. A column that both sides have keeps the value of the
    left side, which is empty for the kind or tags of a child resource.
    """
    for keys in _RE_JOIN_KEYS.finditer(KQL_LITERAL.sub("''", query)):
        names = [keys["left"] or keys["both"], keys["right"] or keys["both"]]
        lowered = [
            len(re.findall(rf"\b{name}\s*=[^=,|]*?\btolower\s*\(", query, re.IGNORECASE))
            for name in names
        ]
        same_name = names[0] == names[1]
        one_sided = lowered[0] == 1 if same_name else bool(lowered[0]) != bool(lowered[1])
        if one_sided or "id" in names:
            return (
                "This join would find no matches: resource ids differ in upper and lower case. "
                "Compute the key with tolower() on both sides, for example siteId = tolower(id), "
                "and join on siteId."
            )
    code = KQL_LITERAL.sub("''", query)
    for join in _RE_JOIN.finditer(code):
        left = _projected(code[: join.start()])
        end = _clause_end(code, join.end(), stop_at_pipe=False)
        right = _projected(code[join.end() : end]) or set()
        hidden = [name for name in _OFTEN_EMPTY if name in right and (left is None or name in left)]
        if hidden:
            return (
                f"After this join '{hidden[0]}' is the column of the left table, not of the right "
                f"one. Rename it in the project of the right side, for example app{hidden[0].title()}"
                f" = tostring({hidden[0]}), and use that name after the join."
            )
    return ""


def _projected(query: str) -> Optional[set[str]]:
    """Column names of the last project, or None when all columns are still there."""
    projects = list(_RE_PROJECT.finditer(query))
    if not projects:
        return None
    start = projects[-1].end()
    names = set()
    for item in _items(query[start : _clause_end(query, start)]):
        assignment = _RE_ASSIGNMENT.fullmatch(item)
        names.add((assignment[1] if assignment else item).strip(" []'\"").casefold())
    return names
