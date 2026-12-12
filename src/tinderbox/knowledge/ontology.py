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
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

SCALARS = ("string", "integer", "float", "decimal", "boolean", "date", "datetime", "json")
"""Built-in scalar property types (all property types other than enumerations)."""

Column = Literal["text", "number"]
"""Store index column used for comparisons: ``"text"`` or ``"number"``."""

_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?")
_NAMESPACE = re.compile(r"^[a-z][a-z0-9_]*$")
_SHORT_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*([smhdw])$", re.IGNORECASE)
_ISO_DURATION = re.compile(
    r"^P(?:(?P<weeks>\d+)W|(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)


def parse_duration(raw: str | int | float | timedelta | None) -> timedelta | None:
    """Parse a human shorthand (``'7d'``, ``'24h'``, ``'30m'``, ``'10s'``, ``'2w'``),
    ISO-8601 duration (``'P7D'``, ``'PT12H'``), or positive seconds into a ``timedelta``.
    """
    if raw is None:
        return None
    if isinstance(raw, timedelta):
        if raw.total_seconds() <= 0:
            raise ValueError("duration must be positive")
        return raw
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if raw <= 0 or not math.isfinite(raw):
            raise ValueError(f"duration must be a positive finite number of seconds, got {raw!r}")
        return timedelta(seconds=float(raw))
    if not isinstance(raw, str):
        raise ValueError(f"invalid duration {raw!r}: expected text like '7d', '24h', or 'P7D'")
    text = raw.strip()
    if not text:
        return None
    short = _SHORT_DURATION.fullmatch(text)
    if short is not None:
        amount = float(short.group(1))
        unit = short.group(2).lower()
        if amount <= 0:
            raise ValueError(f"duration must be positive, got {raw!r}")
        scale = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}[unit]
        return timedelta(seconds=amount * scale)
    iso = _ISO_DURATION.fullmatch(text)
    if iso is not None and any(iso.groupdict().values()):
        weeks = int(iso.group("weeks") or 0)
        days = int(iso.group("days") or 0)
        hours = int(iso.group("hours") or 0)
        minutes = int(iso.group("minutes") or 0)
        seconds = float(iso.group("seconds") or 0.0)
        delta = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
        if delta.total_seconds() <= 0:
            raise ValueError(f"duration must be positive, got {raw!r}")
        return delta
    raise ValueError(f"invalid duration {raw!r}: expected shorthand like '7d', '24h', '30m' or ISO-8601 like 'P7D'")


class TinderboxExtension(BaseModel):
    """Typed built-in ``extensions.tinderbox`` lifecycle configuration on an ``EntityType``."""

    model_config = ConfigDict(extra="forbid")

    default_tier: Literal["bronze", "silver", "gold"] = "bronze"
    bronze_ttl: str | None = None
    silver_ttl: str | None = None

    @field_validator("bronze_ttl", "silver_ttl")
    @classmethod
    def _valid_ttl(cls, value: str | None) -> str | None:
        if value is not None:
            parse_duration(value)
        return value


def _validate_extensions(value: Any, *, validate_tinderbox_type: bool = False) -> dict[str, dict[str, JsonValue]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("extensions must be a mapping of namespace -> object")
    out: dict[str, dict[str, JsonValue]] = {}
    for ns, payload in value.items():
        if not isinstance(ns, str) or _NAMESPACE.fullmatch(ns) is None:
            raise ValueError(f"extension namespace {ns!r} must match ^[a-z][a-z0-9_]*$")
        if not isinstance(payload, dict):
            raise ValueError(f"extension namespace '{ns}' must map to an object, not {type(payload).__name__}")
        if validate_tinderbox_type and ns == "tinderbox":
            TinderboxExtension.model_validate(payload)
        out[ns] = payload
    return out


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
        extensions: Optional namespaced application/plugin metadata (outside core schema identity).
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: str = "string"
    required: bool = False
    identity: bool = False
    description: str | None = None
    extensions: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)

    @field_validator("extensions", mode="before")
    @classmethod
    def _check_extensions(cls, value: Any) -> dict[str, dict[str, JsonValue]]:
        return _validate_extensions(value, validate_tinderbox_type=False)


class EntityType(BaseModel):
    """Schema definition of an entity type and its properties."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    description: str | None = None
    properties: list[Property]
    extensions: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)

    @field_validator("extensions", mode="before")
    @classmethod
    def _check_extensions(cls, value: Any) -> dict[str, dict[str, JsonValue]]:
        return _validate_extensions(value, validate_tinderbox_type=True)

    @property
    def medallion(self) -> TinderboxExtension:
        """Parsed ``extensions.tinderbox`` lifecycle configuration (with backward-compatible defaults)."""
        raw = self.extensions.get("tinderbox")
        return TinderboxExtension.model_validate(raw) if raw is not None else TinderboxExtension()

    @property
    def default_tier(self) -> Literal["bronze", "silver", "gold"]:
        """Default medallion tier for newly written entities of this type."""
        return self.medallion.default_tier

    @property
    def bronze_ttl(self) -> timedelta | None:
        """Default valid-time TTL applied to newly written Bronze entities of this type, if configured."""
        return parse_duration(self.medallion.bronze_ttl)

    @property
    def silver_ttl(self) -> timedelta | None:
        """Default re-verification TTL applied when promoting entities of this type to Silver, if configured."""
        return parse_duration(self.medallion.silver_ttl)

    def without_extensions(self) -> EntityType:
        """Return a copy stripped of ``extensions`` (used to check semantic schema equality)."""
        return self.model_copy(
            update={
                "extensions": {},
                "properties": [prop.model_copy(update={"extensions": {}}) for prop in self.properties],
            }
        )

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
