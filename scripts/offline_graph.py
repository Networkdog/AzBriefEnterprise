"""Offline Resource Graph: a bounded KQL engine for evaluations without a tenant.

It runs the queries of the research step against the synthetic organization in
``scripts/sample_environment.py`` or against an azsnapshot NDJSON export. This module is
development tooling and is not part of the deployed package.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from src.agent.scope import current_analysis_scope
from src.services.kql import sanitize_kql
from src.services.resource_graph import PAGE_SIZE, QueryResult, apply_scope

_COLUMNS = (
    "id name type tenantId kind location resourceGroup subscriptionId managedBy sku plan "
    "properties tags identity zones extendedLocation"
).split()
_DYNAMIC = re.compile(
    r"(?:properties|sku|plan|tags|identity|zones|extendedLocation)\b[\w.\[\]'\"]*"
)
_WORDS = frozenset(
    "and or not in has contains startswith endswith matches regex between asc desc by true false "
    "null nulls first last to typeof has_any has_all has_cs contains_cs".split()
)
# A real tenant answers these with no rows when nothing of the kind exists.
_OTHER_TABLES = frozenset(
    "advisorresources aksresources alertsmanagementresources appserviceresources "
    "authorizationresources batchresources cognitiveservicesresources computeresources "
    "desktopvirtualizationresources dnsresources extendedlocationresources featureresources "
    "guestconfigurationresources healthresources insightsresources "
    "kubernetesconfigurationresources kustoresources maintenanceresources "
    "managedservicesresources networkresources patchassessmentresources "
    "patchinstallationresources policyresources recoveryservicesresources resourcechanges "
    "securityresources servicefabricresources servicehealthresources".split()
)


class KqlError(ValueError):
    """The offline engine cannot run this query."""


def _casefold_key(mapping: dict[str, Any], key: str) -> Any:
    if key in mapping:
        return mapping[key]
    target = key.casefold()
    for candidate, value in mapping.items():
        if str(candidate).casefold() == target:
            return value
    return None


@lru_cache(maxsize=4096)
def _path_tokens(path: str) -> list[Any]:
    tokens: list[Any] = []
    position = 0
    path = path.strip()
    identifier = re.compile(r"[A-Za-z_@][A-Za-z0-9_@]*")
    while position < len(path):
        if path[position] == ".":
            position += 1
            continue
        if path[position] == "[":
            end = _matching_delimiter(path, position, "[", "]")
            raw = path[position + 1 : end].strip()
            if re.fullmatch(r"-?\d+", raw):
                tokens.append(int(raw))
            else:
                tokens.append(_parse_string(raw))
            position = end + 1
            continue
        match = identifier.match(path, position)
        if match is None:
            raise KqlError(f"InvalidQuery: unsupported field path {path!r}")
        tokens.append(match.group(0))
        position = match.end()
    return tokens


def _get_path(row: Any, path: str) -> Any:
    current = row
    for token in _path_tokens(path):
        if isinstance(token, int):
            if not isinstance(current, list):
                return None
            index = token if token >= 0 else len(current) + token
            if index < 0 or index >= len(current):
                return None
            current = current[index]
        elif isinstance(current, dict):
            current = current.get(token)  # names are case-sensitive in Resource Graph as well
        else:
            return None
    return current


def _matching_delimiter(text: str, start: int, opening: str, closing: str) -> int:
    depth = 0
    quote = ""
    position = start
    while position < len(text):
        char = text[position]
        if quote:
            if char == quote:
                if position + 1 < len(text) and text[position + 1] == quote:
                    position += 2
                    continue
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return position
        position += 1
    raise KqlError(f"InvalidQuery: unclosed {opening!r} in {text!r}")


def _is_boundary(text: str, position: int) -> bool:
    return (
        position < 0
        or position >= len(text)
        or not (text[position].isalnum() or text[position] == "_")
    )


@lru_cache(maxsize=4096)
def _split_top_level(text: str, delimiter: str, *, keyword: bool = False) -> list[str]:
    parts: list[str] = []
    start = 0
    position = 0
    quote = ""
    round_depth = 0
    square_depth = 0
    lowered = text.casefold()
    needle = delimiter.casefold()
    while position < len(text):
        char = text[position]
        if quote:
            if char == quote:
                if position + 1 < len(text) and text[position + 1] == quote:
                    position += 2
                    continue
                quote = ""
            position += 1
            continue
        if char in ("'", '"'):
            quote = char
            position += 1
            continue
        if char == "(":
            round_depth += 1
        elif char == ")":
            round_depth -= 1
        elif char == "[":
            square_depth += 1
        elif char == "]":
            square_depth -= 1
        elif round_depth == 0 and square_depth == 0 and lowered.startswith(needle, position):
            before_ok = not keyword or _is_boundary(text, position - 1)
            after = position + len(delimiter)
            after_ok = not keyword or _is_boundary(text, after)
            if before_ok and after_ok:
                parts.append(text[start:position].strip())
                start = after
                position = after
                continue
        position += 1
    parts.append(text[start:].strip())
    return parts


@lru_cache(maxsize=4096)
def _strip_outer_parentheses(text: str) -> str:
    value = text.strip()
    while value.startswith("("):
        try:
            end = _matching_delimiter(value, 0, "(", ")")
        except KqlError:
            break
        if end != len(value) - 1:
            break
        value = value[1:-1].strip()
    return value


@lru_cache(maxsize=4096)
def _parse_string(value: str) -> str:
    value = value.strip()
    verbatim = value.startswith("@")
    value = value.removeprefix("@")
    if len(value) < 2 or value[0] not in ("'", '"') or value[-1] != value[0]:
        raise KqlError(f"InvalidQuery: expected a quoted string, got {value!r}")
    quote = value[0]
    text = value[1:-1].replace(quote * 2, quote)
    if verbatim:
        return text
    if re.search(r"(?<!\\)(?:\\\\)*\\[^\\'\"ntr0abfvxu]", text):
        raise KqlError("ParserFailure")
    escapes = {"n": "\n", "t": "\t", "r": "\r"}
    return re.sub(r"\\(.)", lambda match: escapes.get(match[1], match[1]), text, flags=re.S)


@lru_cache(maxsize=4096)
def _split_assignment(text: str) -> Optional[tuple[str, str]]:
    position = 0
    quote = ""
    round_depth = 0
    square_depth = 0
    while position < len(text):
        char = text[position]
        if quote:
            if char == quote:
                if position + 1 < len(text) and text[position + 1] == quote:
                    position += 2
                    continue
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == "(":
            round_depth += 1
        elif char == ")":
            round_depth -= 1
        elif char == "[":
            square_depth += 1
        elif char == "]":
            square_depth -= 1
        elif char == "=" and round_depth == 0 and square_depth == 0:
            previous = text[position - 1] if position else ""
            following = text[position + 1] if position + 1 < len(text) else ""
            if previous not in ("!", "<", ">", "=") and following not in ("=", "~"):
                name = text[:position].strip()
                expression = text[position + 1 :].strip()
                if name.casefold() == "kind":
                    raise KqlError("ParserFailure")
                match = re.fullmatch(r"\['(\w+)'\]|([A-Za-z_]\w*)", name)
                if match:
                    return match[1] or match[2], expression
        position += 1
    return None


@lru_cache(maxsize=4096)
def _find_operator(text: str, operator: str) -> Optional[int]:
    lowered = text.casefold()
    needle = operator.casefold()
    position = 0
    quote = ""
    round_depth = 0
    square_depth = 0
    while position <= len(text) - len(operator):
        char = text[position]
        if quote:
            if char == quote:
                if position + 1 < len(text) and text[position + 1] == quote:
                    position += 2
                    continue
                quote = ""
            position += 1
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "(":
            round_depth += 1
        elif char == ")":
            round_depth -= 1
        elif char == "[":
            square_depth += 1
        elif char == "]":
            square_depth -= 1
        elif round_depth == 0 and square_depth == 0 and lowered.startswith(needle, position):
            wordish = operator[0].isalnum() or operator[-1].isalnum()
            before_ok = not wordish or _is_boundary(text, position - 1)
            after_ok = not wordish or _is_boundary(text, position + len(operator))
            if before_ok and after_ok:
                return position
        position += 1
    return None


@lru_cache(maxsize=4096)
def _parse_call(text: str) -> Optional[tuple[str, list[str], str]]:
    match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\(", text)
    if match is None:
        return None
    opening = text.find("(", match.start())
    closing = _matching_delimiter(text, opening, "(", ")")
    arguments = _split_top_level(text[opening + 1 : closing], ",")
    if len(arguments) == 1 and not arguments[0]:
        arguments = []
    return match.group(1).casefold(), arguments, text[closing + 1 :].strip()


def _json_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _eval_function(name: str, arguments: list[str], row: dict[str, Any]) -> Any:
    if name in ("iff", "iif"):
        if len(arguments) != 3:
            raise KqlError("InvalidQuery: iff() requires three arguments")
        return (
            _eval_value(arguments[1], row)
            if _eval_expression(arguments[0], row)
            else _eval_value(arguments[2], row)
        )
    if name == "case":
        if len(arguments) < 3:
            raise KqlError("InvalidQuery: case() requires condition/value pairs and a default")
        for index in range(0, len(arguments) - 1, 2):
            if _eval_expression(arguments[index], row):
                return _eval_value(arguments[index + 1], row)
        return _eval_value(arguments[-1], row)
    if name == "not":
        return not _eval_expression(arguments[0], row)
    values = [_eval_value(argument, row) for argument in arguments]
    if name == "tostring":
        return _json_text(values[0] if values else None)
    if name == "tolower":
        return _json_text(values[0] if values else None).lower()
    if name == "toupper":
        return _json_text(values[0] if values else None).upper()
    if name in ("toint", "tolong"):
        number = _to_number(values[0] if values else None)
        return int(number) if number is not None else None
    if name in ("todouble", "toreal"):
        return _to_number(values[0] if values else None)
    if name == "tobool":
        value = values[0] if values else None
        if isinstance(value, bool):
            return value
        return str(value).casefold() == "true" if value is not None else None
    if name == "todatetime":
        value = values[0] if values else None
        if isinstance(value, (int, float)):
            seconds = float(value) / 1000 if abs(float(value)) > 10_000_000_000 else float(value)
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return value
        return value
    if name == "array_length":
        return len(values[0]) if values and isinstance(values[0], list) else 0
    if name == "bag_keys":
        return list(values[0]) if values and isinstance(values[0], dict) else []
    if name == "split":
        source = _json_text(values[0] if values else None)
        separator = _json_text(values[1] if len(values) > 1 else "")
        return source.split(separator)
    if name in ("pack_array", "make_array"):
        return values
    if name == "strcat_array":
        items = values[0] if values and isinstance(values[0], list) else []
        return _json_text(values[1] if len(values) > 1 else "").join(map(_json_text, items))
    if name in ("strcat_delim",):
        return _json_text(values[0]).join(_json_text(value) for value in values[1:])
    if name == "strlen":
        return len(_json_text(values[0] if values else None))
    if name == "trim":
        return _json_text(values[1]).strip(_json_text(values[0])) if len(values) > 1 else ""
    if name == "substring":
        text = _json_text(values[0] if values else None)
        first = int(values[1]) if len(values) > 1 else 0
        return text[first : first + int(values[2])] if len(values) > 2 else text[first:]
    if name in ("extract", "replace_string", "replace_regex"):
        texts = [_json_text(value) for value in values]
        if name == "replace_string":
            return texts[0].replace(texts[1], texts[2])
        if name == "replace_regex":
            return re.sub(texts[1], texts[2], texts[0])
        found = re.search(texts[0], texts[2])
        return found.group(int(values[1])) if found else ""
    if name in ("parse_json", "todynamic"):
        value = values[0] if values else None
        if not isinstance(value, str):
            return value
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    if name == "now":
        return datetime.now(timezone.utc)
    if name == "coalesce":
        return next((value for value in values if value not in (None, "")), None)
    if name == "strcat":
        return "".join(_json_text(value) for value in values)
    if name in ("isnull", "isnotnull", "isempty", "isnotempty"):
        value = values[0] if values else None
        if name == "isnull":
            return value is None
        if name == "isnotnull":
            return value is not None
        if name == "isempty":
            return value is None or value == "" or value == [] or value == {}
        return value is not None and value != "" and value != [] and value != {}
    if name == "has_any":
        source = _json_text(values[0] if values else None).casefold()
        candidates = values[1] if len(values) > 1 else []
        if not isinstance(candidates, list):
            candidates = values[1:]
        return any(_json_text(candidate).casefold() in source for candidate in candidates)
    if name == "dynamic":
        if not arguments:
            return None
        raw = arguments[0].strip()
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise KqlError("InvalidQuery: dynamic() requires valid JSON") from exc
    raise KqlError(f"InvalidQuery: unsupported offline KQL function '{name}'")


def _apply_postfix(value: Any, postfix: str) -> Any:
    remaining = postfix.strip()
    while remaining:
        if not remaining.startswith("["):
            raise KqlError(f"InvalidQuery: unsupported expression suffix {remaining!r}")
        end = _matching_delimiter(remaining, 0, "[", "]")
        raw = remaining[1:end].strip()
        key: Any = int(raw) if re.fullmatch(r"-?\d+", raw) else _parse_string(raw)
        if isinstance(key, int) and isinstance(value, list):
            index = key if key >= 0 else len(value) + key
            value = value[index] if 0 <= index < len(value) else None
        elif isinstance(value, dict):
            value = _casefold_key(value, str(key))
        else:
            value = None
        remaining = remaining[end + 1 :].strip()
    return value


def _eval_value(expression: str, row: dict[str, Any]) -> Any:
    text = _strip_outer_parentheses(expression)
    if not text:
        return None
    lowered = text.casefold()
    if re.match(r"@?['\"]", text) and text[-1] == text.removeprefix("@")[0]:
        return _parse_string(text)
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "dynamic(null)"):
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?(?:\d+\.\d*|\d*\.\d+)", text):
        return float(text)
    call = _parse_call(text)
    if call is not None and (not call[2] or call[2].startswith("[")):
        name, arguments, postfix = call
        return _apply_postfix(_eval_function(name, arguments, row), postfix)
    if text.startswith("(") and text.endswith(")"):
        return [_eval_value(item, row) for item in _split_top_level(text[1:-1], ",")]
    if re.fullmatch(
        r"[A-Za-z_@][A-Za-z0-9_@]*(?:\.[A-Za-z_@][A-Za-z0-9_@]*|\[(?:-?\d+|'[^']*'|\"[^\"]*\")\])*",
        text,
    ):
        return _get_path(row, text)
    if re.search(r"[=!<>]=|=~|!~|[<>]|\b(?:and|or|has|contains|in|startswith|endswith)\b", text):
        return _eval_expression(text, row)
    raise KqlError(f"InvalidQuery: unsupported offline KQL expression {text!r}")


def _equal(left: Any, right: Any, *, insensitive: bool) -> bool:
    if insensitive:
        return _json_text(left).casefold() == _json_text(right).casefold()
    return left == right


def _compare(left: Any, right: Any, operator: str) -> bool:
    insensitive = operator.endswith("~") or operator in (
        "contains",
        "!contains",
        "has",
        "!has",
        "startswith",
        "endswith",
    )
    normalized = operator.rstrip("~").casefold()
    if normalized in ("==", "="):
        return _equal(left, right, insensitive=insensitive)
    if normalized in ("!=", "!"):
        return not _equal(left, right, insensitive=insensitive)
    if normalized in ("in", "!in"):
        candidates = right if isinstance(right, list) else [right]
        found = any(_equal(left, candidate, insensitive=insensitive) for candidate in candidates)
        return not found if normalized == "!in" else found
    left_text = _json_text(left)
    right_text = _json_text(right)
    if insensitive:
        left_text = left_text.casefold()
        right_text = right_text.casefold()
    if normalized in ("contains", "!contains"):
        found = right_text in left_text
        return not found if normalized == "!contains" else found
    if normalized in ("has", "!has"):
        # A whole term, but only where the search text itself begins or ends with a letter.
        before = r"(?<![^\W_])" if re.match(r"[^\W_]", right_text) else ""
        after = r"(?![^\W_])" if re.search(r"[^\W_]$", right_text) else ""
        found = re.search(before + re.escape(right_text) + after, left_text) is not None
        return not found if normalized == "!has" else found
    if normalized == "startswith":
        return left_text.startswith(right_text)
    if normalized == "endswith":
        return left_text.endswith(right_text)
    if normalized == "matches regex":
        flags = re.IGNORECASE if "(?i)" in right_text else 0
        try:
            return re.search(right_text.replace("(?i)", ""), left_text, flags) is not None
        except re.error as exc:
            raise KqlError(f"InvalidQuery: invalid regex {right_text!r}") from exc
    left_number = _to_number(left)
    right_number = _to_number(right)
    comparable_left: Any = (
        left_number if left_number is not None and right_number is not None else left_text
    )
    comparable_right: Any = (
        right_number if left_number is not None and right_number is not None else right_text
    )
    if normalized == ">":
        return comparable_left > comparable_right
    if normalized == "<":
        return comparable_left < comparable_right
    if normalized == ">=":
        return comparable_left >= comparable_right
    if normalized == "<=":
        return comparable_left <= comparable_right
    raise KqlError(f"InvalidQuery: unsupported comparison operator {operator!r}")


_COMPARISON_OPERATORS = (
    "matches regex",
    "!contains",
    "startswith",
    "endswith",
    "contains",
    "!in~",
    "in~",
    "!in",
    "in",
    "!has",
    "has",
    "!=",
    "!~",
    "==",
    "=~",
    ">=",
    "<=",
    ">",
    "<",
)


def _eval_expression(expression: str, row: dict[str, Any]) -> bool:
    text = _strip_outer_parentheses(expression)
    or_parts = _split_top_level(text, "or", keyword=True)
    if len(or_parts) > 1:
        return any(_eval_expression(part, row) for part in or_parts)
    and_parts = _split_top_level(text, "and", keyword=True)
    if len(and_parts) > 1:
        return all(_eval_expression(part, row) for part in and_parts)
    if text.casefold().startswith("not "):
        return not _eval_expression(text[4:], row)
    for operator in _COMPARISON_OPERATORS:
        position = _find_operator(text, operator)
        if position is None:
            continue
        left = _eval_value(text[:position], row)
        right_text = text[position + len(operator) :].strip()
        if operator.casefold().rstrip("~") in ("in", "!in"):
            inner = _strip_outer_parentheses(right_text)
            right = [_eval_value(item, row) for item in _split_top_level(inner, ",")]
        else:
            right = _eval_value(right_text, row)
        return _compare(left, right, operator.casefold())
    return bool(_eval_value(text, row))


def _field_name(expression: str) -> str:
    """Name of a column without an alias: tostring(properties.sku) becomes properties_sku."""
    text = re.sub(r"^to\w+\s*\((.*)\)$", r"\1", expression.strip(), flags=re.S)
    return re.sub(r"[^\w@]+", "_", text).strip("_") or text


def _extend_rows(rows: Iterable[dict[str, Any]], specification: str) -> Iterator[dict[str, Any]]:
    assignments = []
    for item in _split_top_level(specification, ","):
        assignment = _split_assignment(item)
        if assignment is None:
            raise KqlError(f"InvalidQuery: extend item requires alias = expression: {item!r}")
        assignments.append(assignment)
    for source in _with_columns(rows, [expression for _, expression in assignments]):
        yield {**source, **{name: _eval_value(value, source) for name, value in assignments}}


def _with_columns(
    rows: Iterable[dict[str, Any]], expressions: list[str]
) -> Iterator[dict[str, Any]]:
    """Pass rows on, unless an expression names a column that did not exist before the clause."""
    for number, row in enumerate(rows):
        if number == 0:
            for expression in expressions:
                code = re.sub(r"@?'[^']*'|@?\"[^\"]*\"", "''", expression)
                for match in re.finditer(r"(?<![\w.$\]'])[A-Za-z_]\w*(?!\s*[(\w])", code):
                    if match[0].casefold() not in _WORDS and match[0] not in row:
                        raise KqlError(f"Failed to resolve scalar expression named '{match[0]}'")
        yield row


def _project_rows(rows: Iterable[dict[str, Any]], specification: str) -> Iterator[dict[str, Any]]:
    projections = []
    for item in _split_top_level(specification, ","):
        assignment = _split_assignment(item)
        projections.append(assignment or (_field_name(item), item))
    for row in _with_columns(rows, [expression for _, expression in projections]):
        yield {name: _eval_value(expression, row) for name, expression in projections}


def _where_rows(rows: Iterable[dict[str, Any]], expression: str) -> Iterator[dict[str, Any]]:
    for row in _with_columns(rows, [expression]):
        if _eval_expression(expression, row):
            yield row


def _mv_expand_rows(rows: Iterable[dict[str, Any]], specification: str) -> Iterator[dict[str, Any]]:
    text = re.sub(r"\s+to\s+typeof\s*\([^)]*\)\s*$", "", specification, flags=re.I)
    assignment = _split_assignment(text)
    name, expression = assignment or (_field_name(text), text)
    for source in _with_columns(rows, [expression]):
        value = _eval_value(expression, source)
        if not isinstance(value, list):
            continue
        for item in value:
            row = dict(source)
            row[name] = item
            yield row


def _hashable(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _summarize(rows: Iterable[dict[str, Any]], specification: str) -> list[dict[str, Any]]:
    by_parts = _split_top_level(specification, "by", keyword=True)
    if len(by_parts) > 2:
        raise KqlError("InvalidQuery: summarize supports a single by clause")
    aggregate_text = by_parts[0]
    group_specs = []
    if len(by_parts) == 2:
        for item in _split_top_level(by_parts[1], ","):
            assignment = _split_assignment(item)
            group_specs.append(assignment or (_field_name(item), item))

    aggregate_specs = []
    for item in _split_top_level(aggregate_text, ","):
        assignment = _split_assignment(item)
        output_name, expression = assignment or ("", item)
        call = _parse_call(expression)
        if call is None or call[2]:
            raise KqlError(f"InvalidQuery: unsupported summarize expression {item!r}")
        function, arguments, _ = call
        if not output_name:
            output_name = "count_" if function == "count" else f"{function}_"
        if function not in (
            "count",
            "countif",
            "dcount",
            "sum",
            "min",
            "max",
            "avg",
            "make_set",
            "make_list",
            "any",
            "take_any",
        ):
            raise KqlError(f"InvalidQuery: unsupported summarize function '{function}'")
        aggregate_specs.append((output_name, function, arguments))

    groups: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
    used = [expression for _, expression in group_specs]
    used += [argument for _, _, arguments in aggregate_specs for argument in arguments]
    for number, row in enumerate(_with_columns(rows, used)):
        raw_group = tuple(_eval_value(expression, row) for _, expression in group_specs)
        if number == 0:
            for (name, expression), value in zip(group_specs, raw_group):
                # A column of the table is dynamic until a query replaces it with text.
                if _DYNAMIC.fullmatch(expression.strip()) and (
                    "." in expression or value is None or isinstance(value, (dict, list))
                ):
                    raise KqlError(
                        f"Summarize group key '{name}' is of a 'dynamic' type. Please use an "
                        f"explicit cast, for example tostring({expression.strip()})"
                    )
        key = tuple(_hashable(value) for value in raw_group)
        state = groups.setdefault(
            key,
            {
                "group": raw_group,
                "values": {name: [] for name, _, _ in aggregate_specs},
                "count": 0,
            },
        )
        state["count"] += 1
        for name, function, arguments in aggregate_specs:
            if function == "count":
                continue
            if function == "countif":
                state["values"][name].append(
                    bool(arguments and _eval_expression(arguments[0], row))
                )
            else:
                value = _eval_value(arguments[0], row) if arguments else None
                state["values"][name].append(value)

    if not groups and not group_specs:
        groups[()] = {
            "group": (),
            "values": {name: [] for name, _, _ in aggregate_specs},
            "count": 0,
        }

    output = []
    for state in groups.values():
        result = {name: value for (name, _), value in zip(group_specs, state["group"])}
        for name, function, _ in aggregate_specs:
            values = state["values"][name]
            if function == "count":
                result[name] = state["count"]
            elif function == "countif":
                result[name] = sum(1 for value in values if value)
            elif function == "dcount":
                result[name] = len({_hashable(value) for value in values if value is not None})
            elif function in ("make_set", "make_list"):
                items = [value for value in values if value not in (None, "")]
                distinct = {_hashable(value): value for value in items}
                result[name] = list(distinct.values()) if function == "make_set" else items
            elif function in ("any", "take_any"):
                result[name] = next((value for value in values if value is not None), None)
            else:
                numeric = [number for value in values if (number := _to_number(value)) is not None]
                if function == "sum":
                    result[name] = sum(numeric)
                elif function == "min":
                    result[name] = min(values) if values else None
                elif function == "max":
                    result[name] = max(values) if values else None
                elif function == "avg":
                    result[name] = sum(numeric) / len(numeric) if numeric else None
        output.append(result)
    return output


def _sort_value(value: Any) -> tuple[bool, Any]:
    if value is None:
        return True, ""
    if isinstance(value, datetime):
        return False, value.timestamp()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return False, value
    return False, _json_text(value).casefold()


def _order_rows(rows: Iterable[dict[str, Any]], specification: str) -> list[dict[str, Any]]:
    ordered = list(rows)
    keys = []
    for item in _split_top_level(specification, ","):
        match = re.match(
            r"^(.*?)(?:\s+(asc|desc))?(?:\s+nulls\s+(?:first|last))?$",
            item.strip(),
            re.I,
        )
        if match is None:
            raise KqlError(f"InvalidQuery: invalid order by item {item!r}")
        keys.append((match.group(1).strip(), (match.group(2) or "asc").casefold()))
    ordered = list(_with_columns(ordered, [expression for expression, _ in keys]))
    for expression, direction in reversed(keys):
        ordered.sort(
            key=lambda row, expr=expression: _sort_value(_eval_value(expr, row)),
            reverse=direction == "desc",
        )
    return ordered


class KqlEngine:
    """Execute a bounded Resource Graph KQL subset over in-memory tables."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]]) -> None:
        empty = dict.fromkeys(_COLUMNS)
        self.tables = {
            name.casefold(): [{**empty, **row} for row in rows] for name, rows in tables.items()
        }

    def _rows(self, table: str) -> list[dict[str, Any]]:
        rows = self.tables.get(table.casefold())
        if rows is None and table.casefold() in _OTHER_TABLES:
            return []
        if rows is None:
            raise KqlError(
                f"InvalidQuery: there is no table '{table}'. "
                f"Available tables: {', '.join(sorted(self.tables))}"
            )
        return rows

    def _join(self, left: Iterable[dict[str, Any]], specification: str) -> list[dict[str, Any]]:
        match = re.match(r"(?:kind\s*=\s*(\w+)\s*)?\(", specification, re.I)
        flavor = (match[1] or "innerunique").casefold() if match else ""
        if match is None or flavor not in ("innerunique", "inner", "leftouter"):
            raise KqlError("InvalidQuery: use join kind=inner or kind=leftouter (query) on key")
        closing = _matching_delimiter(specification, match.end() - 1, "(", ")")
        right = self.execute(specification[match.end() : closing])
        keys = re.sub(r"^\s*on\s+", "", specification[closing + 1 :], flags=re.I)
        pairs = []
        for item in _split_top_level(keys, ","):
            sides = re.fullmatch(r"\$left\.(\w+)\s*==\s*\$right\.(\w+)", item.strip())
            pairs.append((sides[1], sides[2]) if sides else (item.strip(), item.strip()))

        left = _with_columns(left, [name for name, _ in pairs])
        right = list(_with_columns(right, [name for _, name in pairs]))
        matches: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for row in right:
            matches.setdefault(tuple(_hashable(row.get(key)) for _, key in pairs), []).append(row)
        nothing = [dict.fromkeys(right[0])] if right and flavor == "leftouter" else []
        joined, seen = [], set()
        for row in left:
            key = tuple(_hashable(row.get(name)) for name, _ in pairs)
            if flavor == "innerunique" and key in seen:
                continue
            seen.add(key)
            for other in matches.get(key, nothing):
                # Resource Graph appends 1 to a column that both sides have.
                extra = {f"{name}1" if name in row else name: other[name] for name in other}
                joined.append({**row, **extra})
        return joined

    def execute(self, query: str) -> list[dict[str, Any]]:
        """Run one query and return its rows."""
        cleaned = re.sub(r"(?m)^\s*//.*$", "", query).strip().rstrip(";")
        if re.search(r"\b(?:union|let|datatable|toscalar|render)\b", cleaned, re.I):
            raise KqlError(
                "InvalidQuery: the offline engine does not support union, let, datatable, "
                "toscalar, or render"
            )
        clauses = _split_top_level(cleaned, "|")
        if not clauses or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", clauses[0]):
            raise KqlError("InvalidQuery: query must start with an exported table name")
        rows: Iterable[dict[str, Any]] = self._rows(clauses[0])

        for clause in clauses[1:]:
            clause = clause.strip()
            if not clause:
                continue
            lowered = clause.casefold()
            if lowered.startswith("where "):
                rows = _where_rows(rows, clause[6:].strip())
            elif lowered.startswith("extend "):
                rows = _extend_rows(rows, clause[7:].strip())
            elif lowered.startswith("project-away "):
                fields = [item.strip() for item in _split_top_level(clause[13:], ",")]
                source = rows
                rows = (
                    {key: value for key, value in row.items() if key not in fields}
                    for row in source
                )
            elif lowered.startswith("project-rename "):
                renames = []
                for item in _split_top_level(clause[15:], ","):
                    assignment = _split_assignment(item)
                    if assignment is None:
                        raise KqlError(f"InvalidQuery: project-rename requires new = old: {item!r}")
                    renames.append(assignment)
                source = rows

                def _rename(iterator: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
                    for source_row in iterator:
                        row = dict(source_row)
                        for new_name, old_name in renames:
                            row[new_name] = _eval_value(old_name, row)
                            row.pop(old_name, None)
                        yield row

                rows = _rename(source)
            elif lowered.startswith("project "):
                rows = _project_rows(rows, clause[8:].strip())
            elif lowered.startswith("summarize "):
                rows = _summarize(rows, clause[10:].strip())
            elif lowered.startswith("order by "):
                rows = _order_rows(rows, clause[9:].strip())
            elif lowered.startswith("sort by "):
                rows = _order_rows(rows, clause[8:].strip())
            elif lowered.startswith("take ") or lowered.startswith("limit "):
                match = re.fullmatch(r"(?:take|limit)\s+(\d+)", clause, re.I)
                if match is None:
                    raise KqlError(f"InvalidQuery: invalid row limit {clause!r}")
                limit = int(match.group(1))
                source = rows
                rows = (row for index, row in enumerate(source) if index < limit)
            elif lowered.startswith("top "):
                match = re.match(r"^top\s+(\d+)\s+by\s+(.+)$", clause, re.I | re.S)
                if match is None:
                    raise KqlError(f"InvalidQuery: invalid top clause {clause!r}")
                rows = _order_rows(rows, match.group(2))[: int(match.group(1))]
            elif lowered.startswith("distinct "):
                fields = [item.strip() for item in _split_top_level(clause[9:], ",")]
                seen = set()
                distinct_rows = []
                for row in rows:
                    projected = {field: _eval_value(field, row) for field in fields}
                    key = tuple(_hashable(value) for value in projected.values())
                    if key not in seen:
                        seen.add(key)
                        distinct_rows.append(projected)
                rows = distinct_rows
            elif lowered.startswith("mv-expand "):
                rows = _mv_expand_rows(rows, clause[10:].strip())
            elif lowered.startswith("join "):
                rows = self._join(rows, clause[5:].strip())
            elif lowered in ("count", "count()"):
                rows = [{"Count": sum(1 for _ in rows)}]
            else:
                raise KqlError(
                    f"InvalidQuery: unsupported offline KQL operator in clause {clause!r}"
                )

        return list(rows)


class OfflineArm:
    """ARM stand-in: the subscriptions and the resources that the tables contain."""

    def __init__(
        self, subscriptions: list[dict[str, str]], tables: dict[str, list[dict[str, Any]]]
    ) -> None:
        self._subscriptions = subscriptions
        self._tables = tables

    async def subscriptions(self) -> list[dict[str, str]]:
        return self._subscriptions

    async def get(self, path: str, api_version: str, **_: Any) -> Any:
        wanted = path.split("?")[0].rstrip("/").casefold()
        for rows in self._tables.values():
            for row in rows:
                if str(row.get("id") or "").casefold() == wanted:
                    return row
        raise KqlError("Offline, only existing resources can be read by their id")


class OfflineResourceGraph:
    """Drop-in replacement for ``ResourceGraphService`` backed by in-memory tables."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]]) -> None:
        self._engine = KqlEngine(tables)
        containers = tables.get("ResourceContainers") or []
        self._names = {
            str(row["subscriptionId"]): str(row["name"])
            for row in containers
            if str(row.get("type", "")).casefold() == "microsoft.resources/subscriptions"
        }
        subscriptions = [{"id": key, "name": name} for key, name in self._names.items()]
        self.arm = OfflineArm(subscriptions, tables)

    @classmethod
    def from_snapshot(cls, directory: str | Path) -> "OfflineResourceGraph":
        """Load every ``*.ndjson`` table of an azsnapshot export."""
        root = Path(directory).expanduser().resolve()
        tables = {
            path.stem: [
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for path in sorted(root.glob("*.ndjson"))
        }
        lowered = {name.casefold(): rows for name, rows in tables.items()}
        if "resources" not in lowered or "resourcecontainers" not in lowered:
            raise KqlError("A snapshot needs resources.ndjson and resourcecontainers.ndjson")
        return cls({**lowered, "ResourceContainers": lowered["resourcecontainers"]})

    async def query(self, kql: str, *, max_rows: int = PAGE_SIZE) -> QueryResult:
        """Run one query; the signature matches ``ResourceGraphService.query``."""
        scope = current_analysis_scope()
        kql = executed = apply_scope(sanitize_kql(kql), scope)
        if scope.subscriptions:
            # The service sends subscriptions with the request instead of filtering in KQL.
            table, separator, rest = kql.partition("|")
            allowed = ", ".join(f"'{item}'" for item in scope.subscriptions)
            executed = f"{table}| where subscriptionId in~ ({allowed}) {separator}{rest}"
        matched = await asyncio.to_thread(self._engine.execute, executed)
        rows = [dict(row) for row in matched[:max_rows]]
        for row in rows:
            subscription = str(row.get("subscriptionId") or "")
            if subscription:
                row["subscriptionName"] = self._names.get(subscription, subscription)
        return QueryResult(kql=kql, rows=rows, total=len(matched))
