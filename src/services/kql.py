"""Deterministic Resource Graph KQL normalization shared by queries and scope filters."""

from __future__ import annotations

import re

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
        literals[token] = match.group(0)
        return token

    query = KQL_LITERAL.sub(protect_literal, query)

    # 1. Fix '| top N' without 'by' clause → '| take N'
    query = _RE_TOP_WITHOUT_BY.sub(r"| take \1", query)

    # 2. Fix stray 'top N' not preceded by pipe → '| take N'
    query = _RE_STRAY_TOP.sub(r" | take \1", query)

    # 4. Fix 'project-except' (not supported in Resource Graph) → 'project-away'
    query = _RE_PROJECT_EXCEPT.sub("project-away", query)

    # 5. Fix 'let' statements (not supported in Resource Graph).
    #    Inline each `let NAME = VALUE;` into later NAME references BEFORE removing
    #    the declaration. Removing the let alone leaves NAME as a dangling
    #    identifier, so the re-query fails again ("Failed to resolve ... 'NAME'").
    let_decls = _RE_LET_DECL.findall(query)
    if let_decls:
        query = _RE_LET_STATEMENT.sub("", query)
        for _name, _value in let_decls:
            query = re.sub(rf"\b{re.escape(_name)}\b", lambda _m, _v=_value: _v, query)

    # 6. Fix missing table name — query must start with a table reference
    if query.lstrip().startswith("|"):
        query = "Resources\n" + query

    # 7. Fix 'render' operator (not supported in Resource Graph)
    query = _RE_RENDER.sub("", query)

    # 10. Fix missing pipe before operators (order by, summarize, etc.)
    query = _RE_MISSING_PIPE.sub(r" | \1 ", query)

    # 11. Remove duplicate pipes (|| or | |)
    query = _RE_DUPLICATE_PIPES.sub("|", query)

    # 12. Strip trailing semicolons
    query = query.rstrip("; \n")

    for token, literal in literals.items():
        query = query.replace(token, literal)

    return query.strip()
