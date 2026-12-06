"""PostgREST-syntax query parameter parser for listing and filtering entities.

Example query string::

    price=gt.100&status=in.(open,held)&order=placed_on.desc&limit=10

Ported from ``flint.graph.query`` (lines 62–388, 2026-12-02), retaining only
parsing into ``ParsedQuery`` (without SurrealQL generation). ``selection.py``
validates and compiles a ``ParsedQuery`` against an ``Ontology``.

Extends the original parser with ``select=*`` (select all properties), which
PostgREST clients send when no explicit projection is requested.

Reference: https://docs.postgrest.org/en/stable/references/api.html
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

RESERVED_PARAMS = frozenset({
    "select", "order", "limit", "offset",
    "or", "and", "not.or", "not.and",
})

MAX_LIMIT = 100
"""Maximum allowed ``limit`` for a paged query."""

_FIELD_RE = re.compile(r"[a-z][a-z0-9_]*")
_MAX_RECURSION = 4

AGGREGATE_FUNCTIONS = frozenset({"count", "sum", "avg", "min", "max"})


class Operator(StrEnum):
    eq = "eq"
    neq = "neq"
    gt = "gt"
    gte = "gte"
    lt = "lt"
    lte = "lte"
    like = "like"
    ilike = "ilike"
    in_ = "in"
    is_ = "is"
    fts = "fts"


@dataclass(frozen=True)
class Filter:
    field: str
    op: Operator
    value: str
    negated: bool = False


@dataclass(frozen=True)
class LogicalGroup:
    conjunction: Literal["and", "or"]
    negated: bool
    children: list[Filter | LogicalGroup]


@dataclass(frozen=True)
class SelectTerm:
    field: str | None
    alias: str | None
    aggregate: str | None


@dataclass(frozen=True)
class OrderTerm:
    field: str
    direction: Literal["asc", "desc"] = "asc"
    nulls: Literal["first", "last"] | None = None


@dataclass
class ParsedQuery:
    filters: list[Filter | LogicalGroup] = field(default_factory=list)
    select: list[SelectTerm] | None = None
    order: list[OrderTerm] | None = None
    limit: int = 50
    offset: int = 0

    @property
    def is_aggregate(self) -> bool:
        return self.select is not None and any(
            t.aggregate is not None for t in self.select
        )


class QueryParseError(ValueError):
    pass


class QueryValidationError(ValueError):
    pass


def check_page(parsed: ParsedQuery) -> None:
    """Validate that ``parsed.limit`` is within ``1..MAX_LIMIT`` and ``parsed.offset >= 0``.

    Raises:
        QueryValidationError: If either pagination bound is violated.
    """
    if not 1 <= parsed.limit <= MAX_LIMIT:
        raise QueryValidationError(f"limit must be between 1 and {MAX_LIMIT}")
    if parsed.offset < 0:
        raise QueryValidationError("offset must not be negative")


def parse_filter_value(raw: str) -> tuple[bool, Operator, str]:
    negated = False
    s = raw

    if s.startswith("not."):
        negated = True
        s = s[4:]

    dot = s.find(".")
    if dot == -1:
        raise QueryParseError(f"Missing operator in filter value: {raw!r}")

    op_str = s[:dot]
    value = s[dot + 1:]

    try:
        op = Operator(op_str)
    except ValueError:
        raise QueryParseError(f"Unknown operator: {op_str!r} in {raw!r}")

    return negated, op, value


def parse_quoted(raw: str, at: int = 0) -> tuple[str, int]:
    """Parse a PostgREST double-quoted value starting at ``raw[at]``.

    Characters inside quotes are preserved verbatim (including commas and
    parentheses), with ``\\"`` unescaped to ``"`` and ``\\\\`` to ``\\``.

    Returns:
        ``(value, next_index)`` where ``next_index`` points immediately past the
        closing quote.

    Raises:
        QueryParseError: If the quoted string is unterminated.
    """
    value: list[str] = []
    i = at + 1
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw) and raw[i + 1] in '"\\':
            value.append(raw[i + 1])
            i += 2
        elif ch == '"':
            return "".join(value), i + 1
        else:
            value.append(ch)
            i += 1
    raise QueryParseError(f"A quoted value is not closed: {raw!r}")


def parse_in_list(raw: str) -> list[str]:
    if not (raw.startswith("(") and raw.endswith(")")):
        raise QueryParseError(f"in operator requires parenthesised list: {raw!r}")
    inner = raw[1:-1]
    if not inner:
        raise QueryParseError("in operator list is empty")
    values: list[str] = []
    i = 0
    while True:
        while i < len(inner) and inner[i] == " ":
            i += 1
        if i < len(inner) and inner[i] == '"':
            # A value in quotes is taken as it is written: it may hold a comma.
            value, i = parse_quoted(inner, i)
            while i < len(inner) and inner[i] == " ":
                i += 1
            if i < len(inner) and inner[i] != ",":
                raise QueryParseError(f"in operator: text after a quoted value: {raw!r}")
        else:
            end = inner.find(",", i)
            end = len(inner) if end == -1 else end
            value, i = inner[i:end].strip(), end
        values.append(value)
        if i >= len(inner):
            return values
        i += 1


def parse_is_value(raw: str) -> str:
    if raw not in ("null", "true", "false"):
        raise QueryParseError(
            f"is operator only accepts null, true, false — got: {raw!r}"
        )
    return raw


def _split_top_level(s: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == '"':
            # A comma and a parenthesis in a quoted value divide nothing.
            _, i = parse_quoted(s, i)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(s[start:i])
            start = i + 1
        i += 1
    parts.append(s[start:])
    return parts


def parse_logical_group(
    raw: str,
    conjunction: Literal["and", "or"],
    negated: bool,
    *,
    _depth: int = 0,
) -> LogicalGroup:
    if _depth > _MAX_RECURSION:
        raise QueryParseError(
            f"Logical nesting too deep (max {_MAX_RECURSION})"
        )

    s = raw.strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]

    parts = _split_top_level(s)
    children: list[Filter | LogicalGroup] = []

    for part in parts:
        part = part.strip()
        if not part:
            continue

        nested_neg = False
        check = part
        if check.startswith("not."):
            nested_neg = True
            check = check[4:]

        if check.startswith("and(") and check.endswith(")"):
            inner = check[4:-1]
            children.append(
                parse_logical_group(inner, "and", nested_neg, _depth=_depth + 1)
            )
        elif check.startswith("or(") and check.endswith(")"):
            inner = check[3:-1]
            children.append(
                parse_logical_group(inner, "or", nested_neg, _depth=_depth + 1)
            )
        else:
            dot1 = part.find(".")
            if dot1 == -1:
                raise QueryParseError(
                    f"Invalid filter in logical group: {part!r}"
                )
            field_name = part[:dot1]
            rest = part[dot1 + 1:]
            neg, op, val = parse_filter_value(rest)
            if val.startswith('"'):
                # In a group a comma divides the conditions, so a value with one is in quotes.
                written = val
                val, end = parse_quoted(written)
                if end != len(written):
                    raise QueryParseError(f"Text after a quoted value: {part!r}")
            _validate_field_name(field_name)
            children.append(Filter(field=field_name, op=op, value=val, negated=neg))

    return LogicalGroup(conjunction=conjunction, negated=negated, children=children)


def parse_select(raw: str) -> list[SelectTerm]:
    terms: list[SelectTerm] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue

        if part == "*":
            terms.append(SelectTerm(field="*", alias=None, aggregate=None))
            continue

        if part.endswith("()") and part[:-2] in AGGREGATE_FUNCTIONS:
            terms.append(SelectTerm(field=None, alias=None, aggregate=part[:-2]))
            continue

        alias: str | None = None
        if ":" in part:
            alias, part = part.split(":", 1)
            _validate_alias(alias)

        if part.endswith(")"):
            paren = part.rfind("(")
            if paren != -1:
                func_name = part[paren:-1]
                field_part = part[:paren]
                if field_part.endswith("."):
                    field_part = field_part[:-1]
                elif "." in field_part:
                    last_dot = field_part.rfind(".")
                    func_name = field_part[last_dot + 1:]
                    field_part = field_part[:last_dot]

                if func_name in AGGREGATE_FUNCTIONS:
                    _validate_field_name(field_part)
                    terms.append(SelectTerm(
                        field=field_part, alias=alias, aggregate=func_name,
                    ))
                    continue

        _validate_field_name(part)
        terms.append(SelectTerm(field=part, alias=alias, aggregate=None))

    return terms


def parse_order(raw: str) -> list[OrderTerm]:
    terms: list[OrderTerm] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue

        segments = part.split(".")
        field_name = segments[0]
        _validate_field_name(field_name)

        direction: Literal["asc", "desc"] = "asc"
        nulls: Literal["first", "last"] | None = None

        for seg in segments[1:]:
            if seg in ("asc", "desc"):
                direction = seg  # type: ignore[assignment]
            elif seg == "nullsfirst":
                nulls = "first"
            elif seg == "nullslast":
                nulls = "last"
            else:
                raise QueryParseError(
                    f"Unknown order modifier: {seg!r} in {part!r}"
                )

        terms.append(OrderTerm(field=field_name, direction=direction, nulls=nulls))

    return terms


def _validate_field_name(name: str) -> None:
    if not _FIELD_RE.fullmatch(name):
        raise QueryParseError(f"Invalid field name: {name!r}")


def _validate_alias(alias: str) -> None:
    """Validate that *alias* is a bare identifier without dots (safe for SELECT/GROUP BY/ORDER BY)."""
    if not _FIELD_RE.fullmatch(alias):
        raise QueryParseError(f"Invalid alias: {alias!r}")


def parse_query_params(params: Mapping[str, str]) -> ParsedQuery:
    """Parse PostgREST-style URL query *params* into a ``ParsedQuery``."""
    parsed = ParsedQuery()

    if "limit" in params:
        try:
            parsed.limit = int(params["limit"])
        except (ValueError, TypeError):
            raise QueryParseError(f"Invalid limit: {params['limit']!r}")

    if "offset" in params:
        try:
            parsed.offset = int(params["offset"])
        except (ValueError, TypeError):
            raise QueryParseError(f"Invalid offset: {params['offset']!r}")

    if "select" in params:
        parsed.select = parse_select(params["select"])

    if "order" in params:
        parsed.order = parse_order(params["order"])

    for key in ("or", "and", "not.or", "not.and"):
        if key in params:
            negated = key.startswith("not.")
            conj: Literal["and", "or"] = "or" if key.endswith("or") else "and"
            parsed.filters.append(
                parse_logical_group(params[key], conj, negated)
            )

    for key, value in params.items():
        if key in RESERVED_PARAMS:
            continue
        _validate_field_name(key)
        negated, op, val = parse_filter_value(value)
        parsed.filters.append(Filter(field=key, op=op, value=val, negated=negated))

    return parsed


