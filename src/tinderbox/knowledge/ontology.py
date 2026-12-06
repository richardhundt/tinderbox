"""Ontology schema: entity types, properties, enumerations, and relationships.

Serves as the runtime schema of a knowledge base. Because the underlying store
uses fixed tables rather than per-type DDL, every write is validated against the
ontology at write time.

Matches the platform ontology shape (``docs/ontology-shape.md``): entity types
define ``label`` and ``properties``, properties define ``type``, relationships
define ``type``, ``source``, and ``target``, and ``enumerations`` maps names to
lists of ``{"value", "description"}``. Unknown fields are rejected
(``extra="forbid"``) rather than silently dropped.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

SCALARS = ("string", "integer", "float", "decimal", "boolean", "date", "datetime", "json")
"""Built-in scalar property types (all property types other than enumerations)."""

Column = Literal["text", "number"]
"""Store index column used for comparisons: ``"text"`` or ``"number"``."""

_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?")


class SchemaViolationError(ValueError):
    """Raised when a write violates the ontology or a value does not match its property type."""


class Cell(BaseModel):
    """Normalized property value paired with its typed comparison key.

    Attributes:
        value: Canonical JSON-serializable representation of the value.
        text: Comparison key for ``string``, enumeration, ``date``, and ``datetime``
            values.
        number: Numeric comparison key for ``integer``, ``float``, ``decimal``, and
            ``boolean`` values. Both ``text`` and ``number`` are ``None`` for
            ``json`` values, which are not comparable.
    """

    value: JsonValue
    text: str | None = None
    number: float | None = None


class EnumValue(BaseModel):
    """Single allowed value within an ontology enumeration."""

    model_config = ConfigDict(extra="forbid")

    value: str
    description: str | None = None


class Property(BaseModel):
    """Property definition on an ``EntityType``.

    Attributes:
        name: Lowercase snake_case property name.
        type: One of ``SCALARS`` or the name of a declared enumeration.
        required: Whether the property must be present on every entity of this type.
        identity: Whether this property serves as the entity's unique identity.
        description: Optional human-readable description.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: str = "string"
    required: bool = False
    identity: bool = False
    description: str | None = None


class EntityType(BaseModel):
    """Schema definition of an entity type and its properties."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    description: str | None = None
    properties: list[Property]

    def get_property(self, name: str) -> Property | None:
        """Return the property named *name*, or ``None`` if undefined."""
        return next((one for one in self.properties if one.name == name), None)

    @property
    def identity(self) -> Property:
        """Identity property of this entity type."""
        return next(one for one in self.properties if one.identity)


class Relationship(BaseModel):
    """Allowed directed relationship from ``source`` entities to ``target`` entities."""

    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    source: str
    target: str
    description: str | None = None


class Ontology(BaseModel):
    """Schema defining entity types, relationships, and enumerations for a knowledge base."""

    model_config = ConfigDict(extra="forbid")

    entity_types: list[EntityType]
    relationships: list[Relationship] = []
    enumerations: dict[str, list[EnumValue]] = {}

    @model_validator(mode="after")
    def _validate_references(self) -> Ontology:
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

    # -- schema validation helpers -----------------------------------------------------

    def entity_type(self, label: str) -> EntityType:
        """Return the ``EntityType`` for *label*, or raise ``SchemaViolationError`` if undefined."""
        found = next((one for one in self.entity_types if one.label == label), None)
        if found is None:
            raise SchemaViolationError(f"'{label}' is not an entity type of the ontology")
        return found

    def joins(self, source: str, type: str, target: str) -> bool:
        """Return ``True`` if the ontology permits a *type* link from *source* to *target*."""
        return any(one.type == type and one.source == source and one.target == target for one in self.relationships)

    def column(self, prop: Property) -> Column | None:
        """Return the comparison column for *prop*, or ``None`` if not comparable."""
        if prop.type in ("integer", "float", "decimal", "boolean"):
            return "number"
        return None if prop.type == "json" else "text"

    def cell(self, label: str, prop: Property, value: Any) -> Cell:
        """Validate and normalize *value* for property *prop* on *label*.

        Returns:
            ``Cell`` containing the canonical value and its comparison key.

        Raises:
            SchemaViolationError: If *value* is invalid for *prop*'s scalar type or enumeration.
        """
        where, kind = f"'{label}.{prop.name}'", prop.type
        if kind in self.enumerations:
            values = [one.value for one in self.enumerations[kind]]
            if value not in values:
                raise SchemaViolationError(f"{where} is one of {values}, not {value!r}")
            return Cell(value=value, text=value)
        try:
            return _SCALAR[kind](value)
        except (TypeError, ValueError, InvalidOperation) as error:
            raise SchemaViolationError(f"{where} is a {kind}, and {value!r} is not: {error}") from error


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
    """Store a decimal as an exact decimal string (preserving full precision) with a float comparison key."""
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
    """Normalize a timezone-aware ISO-8601 datetime to UTC with microsecond precision.

    Datetimes represent instants and must include a UTC offset. Formatting as
    fixed-width UTC with microsecond precision ensures lexicographic string
    comparison orders instants chronologically.
    """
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
