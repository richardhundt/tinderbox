"""Domain models for knowledge base entities, links, search results, and mutation operations."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class NotFoundError(LookupError):
    """Raised when a referenced entity does not exist."""


class AuthorityError(ValueError):
    """Raised when a medallion tier transition violates authority or grounding rules."""


AuthorityTier = Literal["bronze", "silver", "gold"]
"""Epistemic authority tier of a knowledge record."""

RecordStatus = Literal["active", "superseded", "revoked", "expired"]
"""Valid-time lifecycle status of a knowledge record."""

TIER_RANK: dict[str, int] = {"gold": 0, "silver": 1, "bronze": 2}
"""Sort precedence for medallion tiers (lower is higher authority)."""

DEFAULT_SCOPE = "default"
"""Default knowledge-graph partition scope for entities written without an explicit scope."""


def validate_scope(scope: str) -> str:
    """Validate and normalize a non-empty entity scope label.

    Raises:
        ValueError: If *scope* is empty or whitespace-only.
    """
    cleaned = scope.strip()
    if not cleaned:
        raise ValueError("scope must be a non-empty string")
    return cleaned

_GROUNDING_ENVELOPE = "__grounding__"


class Ref(BaseModel):
    """Entity reference pairing an entity type label with its stringified identity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str
    id: str


class Grounding(BaseModel):
    """Structured empirical grounding record attached to an ``EntityVersion``.

    Carries the promotion/verification scheme (e.g. ``confidence``, ``corroboration``,
    ``roi``, ``witness``, ``protocol``, ``auto``, ``manual``), a human-readable
    summary, optional calibrated score, referenced KB entities, verifier identity,
    and arbitrary scheme-specific metadata (such as VLM token logprobs).
    """

    model_config = ConfigDict(extra="forbid")

    scheme: str = "manual"
    summary: str
    score: float | None = None
    refs: list[Ref] = Field(default_factory=list)
    verifier: str | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


def encode_grounding(value: Grounding | str | None) -> str | None:
    """Serialize *value* for the SQLite ``entity_versions.grounding`` column."""
    if value is None:
        return None
    if isinstance(value, Grounding):
        payload = value.model_dump(mode="json", exclude_none=True)
        return json.dumps({_GROUNDING_ENVELOPE: 1, **payload}, ensure_ascii=False, separators=(",", ":"))
    text = value.strip()
    return text or None


def decode_grounding(raw: str | None) -> tuple[str | None, Grounding | None]:
    """Decode a stored ``grounding`` column into ``(summary_text, structured_grounding)``."""
    if raw is None:
        return None, None
    stripped = raw.strip()
    if stripped.startswith("{") and f'"{_GROUNDING_ENVELOPE}"' in stripped:
        try:
            data = json.loads(stripped)
            if isinstance(data, dict) and data.get(_GROUNDING_ENVELOPE) == 1:
                body = {k: v for k, v in data.items() if k != _GROUNDING_ENVELOPE}
                detail = Grounding.model_validate(body)
                return detail.summary, detail
        except Exception:
            pass
    return raw, None


class Entity(BaseModel):
    """An entity with its type, identity, and populated properties.

    Unset properties are omitted from ``properties``.
    """

    model_config = ConfigDict(extra="forbid")

    type: str
    id: str
    properties: dict[str, JsonValue]
    scope: str = DEFAULT_SCOPE

    @property
    def ref(self) -> Ref:
        return Ref(type=self.type, id=self.id)


class EntityVersion(BaseModel):
    """Immutable bi-temporal and medallion snapshot of one entity version.

    Attributes:
        type: Entity type label.
        id: Entity identity string.
        version: 1-based monotonically increasing version number for ``(type, id)``.
        op: Operation that created this version (``put``, ``promote``, ``revoke``, ``delete``).
        properties: Property snapshot at this version, or ``None`` for a ``delete`` tombstone.
        tier: Medallion authority tier (``bronze``, ``silver``, or ``gold``).
        status: Lifecycle status (``active``, ``superseded``, ``revoked``, or ``expired``).
        valid_from: ISO-8601 UTC start of valid time.
        valid_to: ISO-8601 UTC end of valid time (exclusive), or ``None`` if open-ended.
        recorded_at: ISO-8601 UTC start of transaction time (when written to the store).
        superseded_at: ISO-8601 UTC end of transaction time, or ``None`` for the latest version.
        authored_by: Optional principal, role, or subsystem that authored this version.
        grounding: Optional empirical grounding pointer (commit, test, pass, eval, or ADR).
    """

    model_config = ConfigDict(extra="forbid")

    seq: int | None = None
    type: str
    id: str
    version: int
    op: Literal["put", "promote", "revoke", "delete"] = "put"
    properties: dict[str, JsonValue] | None = None
    scope: str = DEFAULT_SCOPE
    tier: AuthorityTier = "bronze"
    status: RecordStatus = "active"
    valid_from: str
    valid_to: str | None = None
    recorded_at: str
    superseded_at: str | None = None
    authored_by: str | None = None
    grounding: str | None = None
    grounding_detail: Grounding | None = None

    @property
    def ref(self) -> Ref:
        return Ref(type=self.type, id=self.id)


class Link(BaseModel):
    """Directed relationship between two entities."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: Ref
    type: str
    target: Ref


class SearchHit(BaseModel):
    """Trigram search match paired with its relevance score.

    Attributes:
        entity: Matched entity.
        score: Fraction of query trigrams present in the best-matching property
            of ``entity`` (``1.0`` if that property contains all of them).
    """

    entity: Entity
    score: float


class ReachableHit(BaseModel):
    """Entity reached by multi-hop graph traversal paired with its shortest hop distance.

    Attributes:
        entity: Reached entity.
        depth: Shortest number of links from the starting entity (``>= 1``).
    """

    entity: Entity
    depth: int


class Put(BaseModel):
    """Mutation that creates an entity or replaces all of its properties."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["put"] = "put"
    type: str
    properties: dict[str, JsonValue]
    scope: str | None = None
    tier: AuthorityTier | None = None
    valid_to: str | None = None
    authored_by: str | None = None
    grounding: Grounding | str | None = None


class Patch(BaseModel):
    """Mutation that updates selected properties of an existing entity.

    Setting a property to ``None`` (JSON ``null``) unsets it.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["patch"] = "patch"
    type: str
    id: str
    properties: dict[str, JsonValue]
    scope: str | None = None
    tier: AuthorityTier | None = None
    valid_to: str | None = None
    authored_by: str | None = None
    grounding: Grounding | str | None = None


class Merge(BaseModel):
    """Mutation that upserts an entity by merging properties.

    ``properties`` must include the entity's identity property. If the entity
    does not yet exist, all required properties of its type must be supplied or
    validation raises ``SchemaViolationError``.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["merge"] = "merge"
    type: str
    properties: dict[str, JsonValue]
    scope: str | None = None
    tier: AuthorityTier | None = None
    valid_to: str | None = None
    authored_by: str | None = None
    grounding: Grounding | str | None = None


class Delete(BaseModel):
    """Mutation that deletes an entity along with all incoming and outgoing links."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["delete"] = "delete"
    type: str
    id: str


class Join(BaseModel):
    """Mutation that adds a directed link between two entities."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["link"] = "link"
    source: Ref
    type: str
    target: Ref


class Part(BaseModel):
    """Mutation that removes a directed link between two entities."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["unlink"] = "unlink"
    source: Ref
    type: str
    target: Ref


Change = Annotated[Put | Patch | Merge | Delete | Join | Part, Field(discriminator="op")]
"""Discriminated union representing a single mutation in a batch."""
