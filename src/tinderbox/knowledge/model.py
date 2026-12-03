"""What a knowledge base holds and what is written to it: entities, links
and changes."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class NotFound(LookupError):
    """There is no such entity."""


class Ref(BaseModel):
    """The name of an entity: its type, and the value of its identity as
    text."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str
    id: str


class Entity(BaseModel):
    """An entity: its type, its identity, and the value of each property
    that it has.  A property that is not set is not there."""

    model_config = ConfigDict(extra="forbid")

    type: str
    id: str
    properties: dict[str, JsonValue]

    @property
    def ref(self) -> Ref:
        return Ref(type=self.type, id=self.id)


class Link(BaseModel):
    """A relationship between two entities."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: Ref
    type: str
    target: Ref


class Found(BaseModel):
    """An entity that a search found, and the share of the query's
    trigrams that one of its properties has: 1 for the whole query."""

    entity: Entity
    score: float


class Put(BaseModel):
    """Make an entity, or replace each of its properties."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["put"] = "put"
    type: str
    properties: dict[str, JsonValue]


class Patch(BaseModel):
    """Set some properties of an entity that is there; ``null`` unsets one."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["patch"] = "patch"
    type: str
    id: str
    properties: dict[str, JsonValue]


class Merge(BaseModel):
    """Set some properties of an entity, which is made when it is not
    there.  The properties name its identity.  A new entity has each
    property that its type requires, or the change does not fit."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["merge"] = "merge"
    type: str
    properties: dict[str, JsonValue]


class Delete(BaseModel):
    """Remove an entity, and each link from it and to it."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["delete"] = "delete"
    type: str
    id: str


class Join(BaseModel):
    """Add a link."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["link"] = "link"
    source: Ref
    type: str
    target: Ref


class Part(BaseModel):
    """Remove a link."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["unlink"] = "unlink"
    source: Ref
    type: str
    target: Ref


Change = Annotated[Put | Patch | Merge | Delete | Join | Part, Field(discriminator="op")]
"""One change of a batch."""
