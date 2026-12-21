"""Ontology-aware query compilation from ``ParsedQuery`` to ``Selection``.

Validates that all referenced fields exist on the target ``EntityType`` and
coerces raw query strings into typed comparison values (for example, decimals as
numbers and datetimes as UTC instants). Stores translate the resulting
``Selection`` directly into backend queries without inspecting the ontology.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from tinderbox.knowledge.ontology import Column, EntityType, Ontology, Property, SchemaViolationError
from tinderbox.knowledge.query import (
    Filter,
    LogicalGroup,
    Operator,
    ParsedQuery,
    QueryValidationError,
    check_page,
    parse_in_list,
    parse_is_value,
)

Compare = Literal["=", "!=", "<", "<=", ">", ">=", "like", "ilike", "in", "null"]
"""Comparison operator in a ``Condition``.

``like`` and ``ilike`` treat ``*`` as the wildcard. ``null`` matches entities
where the property is unset.
"""

_COMPARE: dict[Operator, Compare] = {
    Operator.eq: "=", Operator.neq: "!=", Operator.gt: ">", Operator.gte: ">=", Operator.lt: "<", Operator.lte: "<=",
    Operator.like: "like", Operator.ilike: "ilike", Operator.in_: "in",
}  # fmt: skip


@dataclass(frozen=True)
class Condition:
    """Single property predicate.

    Except for ``null``, a condition matches only entities that have the
    property set. A negated condition matches entities that have the property
    set to a different value.
    """

    name: str
    column: Column
    compare: Compare
    value: str | float | list[str] | list[float] | None
    negated: bool = False


@dataclass(frozen=True)
class Group:
    conjunction: Literal["and", "or"]
    negated: bool
    children: list[Condition | Group]


@dataclass(frozen=True)
class Order:
    name: str
    column: Column
    descending: bool = False
    nulls: Literal["first", "last"] | None = None


@dataclass(frozen=True)
class Selection:
    """Validated query plan over entities of a single type.

    Matched entities satisfy every predicate in ``where``. If ``order`` is
    empty, results are ordered by entity id.
    """

    type: str
    where: list[Condition | Group] = field(default_factory=list[Condition | Group])
    order: list[Order] = field(default_factory=list[Order])
    limit: int = 50
    offset: int = 0
    select: list[str] | None = None
    """Property names to include in results, or ``None`` for all properties."""
    scopes: tuple[str, ...] | None = None
    """Optional knowledge-graph scope filter, or ``None`` for all scopes."""


def compile_query(ontology: Ontology, type: str, parsed: ParsedQuery, *, scopes: tuple[str, ...] | None = None) -> Selection:
    """Compile *parsed* into a ``Selection`` for entities of *type* under *ontology*.

    Raises:
        QueryValidationError: If the query violates *ontology*, uses unsupported
            features (aggregates, aliases, ``fts``), or fails pagination bounds.
    """
    try:
        entity_type = ontology.entity_type(type)
    except SchemaViolationError as error:
        raise QueryValidationError(str(error)) from error
    check_page(parsed)
    if parsed.is_aggregate:
        raise QueryValidationError("an aggregate is not answered here")
    select = None
    if parsed.select is not None:
        if any(term.alias is not None for term in parsed.select):
            raise QueryValidationError("a property is given under its own name: no alias")
        select = [_property(entity_type, str(term.field)).name for term in parsed.select if term.field != "*"]
        select = None if any(term.field == "*" for term in parsed.select) else select
    order = []
    for term in parsed.order or []:
        prop = _property(entity_type, term.field)
        order.append(Order(prop.name, _column(ontology, entity_type, prop), term.direction == "desc", term.nulls))
    where = [_node(ontology, entity_type, node) for node in parsed.filters]
    return Selection(type=type, where=where, order=order, limit=parsed.limit, offset=parsed.offset, select=select, scopes=scopes)


def _property(entity_type: EntityType, name: str) -> Property:
    prop = entity_type.get_property(name)
    if prop is None:
        raise QueryValidationError(f"'{name}' is not a property of '{entity_type.label}'")
    return prop


def _column(ontology: Ontology, entity_type: EntityType, prop: Property) -> Column:
    column = ontology.column(prop)
    if column is None:
        raise QueryValidationError(f"'{entity_type.label}.{prop.name}' is a {prop.type}, which is not compared")
    return column


def _node(ontology: Ontology, entity_type: EntityType, node: Filter | LogicalGroup) -> Condition | Group:
    if isinstance(node, LogicalGroup):
        return Group(node.conjunction, node.negated, [_node(ontology, entity_type, child) for child in node.children])
    prop = _property(entity_type, node.field)
    where = f"'{entity_type.label}.{prop.name}'"
    if node.op is Operator.fts:
        raise QueryValidationError("a search of text is asked of the search, not of a property")
    if node.op is Operator.is_:
        said = parse_is_value(node.value)
        if said == "null":
            return Condition(prop.name, ontology.column(prop) or "text", "null", None, node.negated)
        if prop.type != "boolean":
            raise QueryValidationError(f"{where} is a {prop.type}: 'is.{said}' is asked of a Boolean")
        return Condition(prop.name, "number", "=", 1.0 if said == "true" else 0.0, node.negated)
    column = _column(ontology, entity_type, prop)
    if node.op in (Operator.like, Operator.ilike):
        if column != "text":
            raise QueryValidationError(f"{where} is a {prop.type}: a pattern is asked of text")
        return Condition(prop.name, column, _COMPARE[node.op], node.value, node.negated)
    raws = parse_in_list(node.value) if node.op is Operator.in_ else [node.value]
    values = [_value(ontology, entity_type, prop, raw) for raw in raws]
    value = values if node.op is Operator.in_ else values[0]
    return Condition(prop.name, column, _COMPARE[node.op], value, node.negated)  # type: ignore[arg-type]  # all values share the same column type


def _value(ontology: Ontology, entity_type: EntityType, prop: Property, raw: str) -> str | float:
    """Parse *raw* query text into the typed store comparison value for *prop*."""
    given: object = raw
    try:
        if prop.type == "integer":
            given = int(raw)
        elif prop.type == "float":
            given = float(raw)
        elif prop.type == "boolean":
            given = {"true": True, "false": False}[raw]
        cell = ontology.cell(entity_type.label, prop, given)
    except (SchemaViolationError, ValueError, KeyError) as error:
        raise QueryValidationError(f"'{entity_type.label}.{prop.name}' is a {prop.type}, and {raw!r} is not") from error
    return cell.number if cell.number is not None else str(cell.text)
