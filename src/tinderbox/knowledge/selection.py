"""The meaning of a parsed query under an ontology: a selection that any
store can answer.

The parser returns fields and raw text.  This module checks that each
field is a property of the entity type, and converts each value to a value
of that property's type.  So the ontology alone decides how a value
compares: a decimal as a number, a datetime as an instant.  A store only
translates a selection into its own SQL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from tinderbox.knowledge.ontology import Column, EntityType, Ontology, Property, Unfit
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
"""How a condition compares.  ``like`` and ``ilike`` take a pattern in
which ``*`` stands for any text.  ``null`` holds when the property is not
set."""

_COMPARE: dict[Operator, Compare] = {
    Operator.eq: "=", Operator.neq: "!=", Operator.gt: ">", Operator.gte: ">=", Operator.lt: "<", Operator.lte: "<=",
    Operator.like: "like", Operator.ilike: "ilike", Operator.in_: "in",
}  # fmt: skip


@dataclass(frozen=True)
class Condition:
    """One property compared with a value.  Except for ``null``, a
    condition holds only for an entity that has the property.  A negated
    condition holds for an entity that has the property with another
    value."""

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
    """The entities of one type that a query selects.  A selected entity
    meets every condition of ``where``.  Without an order, the entities
    come by their id."""

    type: str
    where: list[Condition | Group] = field(default_factory=list[Condition | Group])
    order: list[Order] = field(default_factory=list[Order])
    limit: int = 50
    offset: int = 0
    select: list[str] | None = None
    """The properties to return, or ``None`` for all of them."""


def compiled(ontology: Ontology, type: str, parsed: ParsedQuery) -> Selection:
    """Return the selection that *parsed* asks for among the entities of
    *type*.  Raises ``QueryValidationError`` for a query that does not fit
    the ontology."""
    try:
        entity_type = ontology.entity_type(type)
    except Unfit as error:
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
        described = _property(entity_type, term.field)
        order.append(Order(described.name, _column(ontology, entity_type, described), term.direction == "desc", term.nulls))
    where = [_node(ontology, entity_type, node) for node in parsed.filters]
    return Selection(type=type, where=where, order=order, limit=parsed.limit, offset=parsed.offset, select=select)


def _property(entity_type: EntityType, name: str) -> Property:
    described = entity_type.named(name)
    if described is None:
        raise QueryValidationError(f"'{name}' is not a property of '{entity_type.label}'")
    return described


def _column(ontology: Ontology, entity_type: EntityType, described: Property) -> Column:
    column = ontology.column(described)
    if column is None:
        raise QueryValidationError(f"'{entity_type.label}.{described.name}' is a {described.type}, which is not compared")
    return column


def _node(ontology: Ontology, entity_type: EntityType, node: Filter | LogicalGroup) -> Condition | Group:
    if isinstance(node, LogicalGroup):
        return Group(node.conjunction, node.negated, [_node(ontology, entity_type, child) for child in node.children])
    described = _property(entity_type, node.field)
    where = f"'{entity_type.label}.{described.name}'"
    if node.op is Operator.fts:
        raise QueryValidationError("a search of text is asked of the search, not of a property")
    if node.op is Operator.is_:
        said = parse_is_value(node.value)
        if said == "null":
            return Condition(described.name, ontology.column(described) or "text", "null", None, node.negated)
        if described.type != "boolean":
            raise QueryValidationError(f"{where} is a {described.type}: 'is.{said}' is asked of a Boolean")
        return Condition(described.name, "number", "=", 1.0 if said == "true" else 0.0, node.negated)
    column = _column(ontology, entity_type, described)
    if node.op in (Operator.like, Operator.ilike):
        if column != "text":
            raise QueryValidationError(f"{where} is a {described.type}: a pattern is asked of text")
        return Condition(described.name, column, _COMPARE[node.op], node.value, node.negated)
    raws = parse_in_list(node.value) if node.op is Operator.in_ else [node.value]
    values = [_value(ontology, entity_type, described, raw) for raw in raws]
    value = values if node.op is Operator.in_ else values[0]
    return Condition(described.name, column, _COMPARE[node.op], value, node.negated)  # type: ignore[arg-type]  # the values are all of one column


def _value(ontology: Ontology, entity_type: EntityType, described: Property, raw: str) -> str | float:
    """Return the text of a query as a value of *described*, in the form
    that a store compares."""
    given: object = raw
    try:
        if described.type == "integer":
            given = int(raw)
        elif described.type == "float":
            given = float(raw)
        elif described.type == "boolean":
            given = {"true": True, "false": False}[raw]
        cell = ontology.cell(entity_type.label, described, given)
    except (Unfit, ValueError, KeyError) as error:
        raise QueryValidationError(f"'{entity_type.label}.{described.name}' is a {described.type}, and {raw!r} is not") from error
    return cell.number if cell.number is not None else str(cell.text)
