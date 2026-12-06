"""The ontology: which entity types there are, what properties each has,
and which relationships join them.

It is the schema of a knowledge base.  The store does not have a table
for each type, so the knowledge base checks each write against the
ontology when it makes the write.

The shape is the platform's (its ``docs/ontology-shape.md``): an entity
type is a ``label`` and ``properties``, a property's type is ``type``, a
relationship is ``type``, ``source`` and ``target``, and ``enumerations``
is an object from a name to a list of ``{"value", "description"}``.
Validation rejects a member that this module does not declare; it does not
drop the member.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

SCALARS = ("string", "integer", "float", "decimal", "boolean", "date", "datetime", "json")
"""The types of a property that are not enumerations."""

Column = Literal["text", "number"]
"""How a value is compared: as text, or as a number."""

_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?")


class Unfit(ValueError):
    """Raised when a write does not fit the ontology, or when a value is
    not of its property's type."""


class Cell(BaseModel):
    """A value as a store keeps it: the value in its normal form, and the
    text or the number that it is compared by.  ``text`` is set for a
    string, an enumeration, a date and a datetime.  ``number`` is set for
    an integer, a float, a decimal and a Boolean.  A ``json`` value has
    neither, because it is not compared."""

    value: JsonValue
    text: str | None = None
    number: float | None = None


class EnumValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    description: str | None = None


class Property(BaseModel):
    """A property of an entity type.  ``type`` is one of ``SCALARS`` or
    the name of an enumeration.  ``identity`` marks the property whose
    value names an entity of the type."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: str = "string"
    required: bool = False
    identity: bool = False
    description: str | None = None


class EntityType(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    description: str | None = None
    properties: list[Property]

    def named(self, name: str) -> Property | None:
        """Return the property called *name*, or ``None``."""
        return next((one for one in self.properties if one.name == name), None)

    @property
    def identity(self) -> Property:
        """The property whose value names an entity of this type."""
        return next(one for one in self.properties if one.identity)


class Relationship(BaseModel):
    """A relationship from entities of ``source`` to entities of ``target``."""

    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    source: str
    target: str
    description: str | None = None


class Ontology(BaseModel):
    """The schema of a knowledge base."""

    model_config = ConfigDict(extra="forbid")

    entity_types: list[EntityType]
    relationships: list[Relationship] = []
    enumerations: dict[str, list[EnumValue]] = {}

    @model_validator(mode="after")
    def _holds_together(self) -> Ontology:
        labels = [entity_type.label for entity_type in self.entity_types]
        for label in labels:
            if labels.count(label) > 1:
                raise ValueError(f"the entity type '{label}' is there twice")
        for entity_type in self.entity_types:
            names = [one.name for one in entity_type.properties]
            for name in names:
                if names.count(name) > 1:
                    raise ValueError(f"'{entity_type.label}' has the property '{name}' twice")
            identities = [one for one in entity_type.properties if one.identity]
            if len(identities) != 1:
                raise ValueError(f"'{entity_type.label}' names {len(identities)} properties as its identity; exactly one is expected")
            if identities[0].type not in ("string", "integer"):
                raise ValueError(f"'{entity_type.label}.{identities[0].name}' is the identity, so it is a string or an integer")
            for one in entity_type.properties:
                if one.type not in SCALARS and one.type not in self.enumerations:
                    raise ValueError(f"'{entity_type.label}.{one.name}' has the type '{one.type}', which is no type and no enumeration")
        for relationship in self.relationships:
            for end in (relationship.source, relationship.target):
                if end not in labels:
                    raise ValueError(f"the relationship '{relationship.type}' names the entity type '{end}', which is not there")
        return self

    # -- what a write is held to -------------------------------------------------------

    def entity_type(self, label: str) -> EntityType:
        """Return the entity type *label*, or raise ``Unfit``."""
        found = next((one for one in self.entity_types if one.label == label), None)
        if found is None:
            raise Unfit(f"'{label}' is not an entity type of the ontology")
        return found

    def joins(self, source: str, type: str, target: str) -> bool:
        """Return whether a relationship *type* joins an entity of
        *source* to an entity of *target*."""
        return any(one.type == type and one.source == source and one.target == target for one in self.relationships)

    def column(self, described: Property) -> Column | None:
        """Return the column that a value of *described* is compared by,
        or ``None`` when such a value is not compared."""
        if described.type in ("integer", "float", "decimal", "boolean"):
            return "number"
        return None if described.type == "json" else "text"

    def cell(self, label: str, described: Property, value: Any) -> Cell:
        """Return *value* as a cell of *described*, in its normal form, or
        raise ``Unfit``."""
        where, kind = f"'{label}.{described.name}'", described.type
        if kind in self.enumerations:
            values = [one.value for one in self.enumerations[kind]]
            if value not in values:
                raise Unfit(f"{where} is one of {values}, not {value!r}")
            return Cell(value=value, text=value)
        try:
            return _SCALAR[kind](value)
        except (TypeError, ValueError, InvalidOperation) as error:
            raise Unfit(f"{where} is a {kind}, and {value!r} is not: {error}") from error


def _string(value: Any) -> Cell:
    if not isinstance(value, str):
        raise TypeError("text is expected")
    return Cell(value=value, text=value)


def _integer(value: Any) -> Cell:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("a whole number is expected")
    return Cell(value=value, number=value)


def _float(value: Any) -> Cell:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise TypeError("a finite number is expected")
    return Cell(value=float(value), number=float(value))


def _decimal(value: Any) -> Cell:
    """A decimal is kept as text with all its digits, so that no digit is
    lost.  It is compared as a number."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or _DECIMAL.fullmatch(value) is None:
        raise TypeError("text such as '89.90' is expected")
    return Cell(value=value, number=float(Decimal(value)))


def _boolean(value: Any) -> Cell:
    if not isinstance(value, bool):
        raise TypeError("true or false is expected")
    return Cell(value=value, number=1.0 if value else 0.0)


def _date(value: Any) -> Cell:
    if not isinstance(value, str):
        raise TypeError("text such as '2026-12-02' is expected")
    return Cell(value=date.fromisoformat(value).isoformat(), text=date.fromisoformat(value).isoformat())


def _datetime(value: Any) -> Cell:
    """A datetime names an instant, so it must have an offset.  Its normal
    form is in UTC with six digits of a second, so that comparing two
    texts orders them by time."""
    if not isinstance(value, str):
        raise TypeError("text such as '2026-12-02T09:00:00Z' is expected")
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("it has no offset from UTC")
    normal = at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return Cell(value=normal, text=normal)


def _json(value: Any) -> Cell:
    return Cell(value=value)


_SCALAR = {"string": _string, "integer": _integer, "float": _float, "decimal": _decimal, "boolean": _boolean, "date": _date, "datetime": _datetime, "json": _json}
