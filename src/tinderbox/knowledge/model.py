"""The models of what a knowledge base holds, entities and links, and of
the changes that a caller writes to it."""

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
    that it has.  A property that is not set is absent from
    ``properties``."""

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
    """An entity that a search found, with its score.  The score is the
    share of the query's trigrams that one of the entity's properties has,
    and it is 1 when that property has all of them."""

    entity: Entity
    score: float


class Put(BaseModel):
    """A change that creates an entity, or replaces all of its
    properties."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["put"] = "put"
    type: str
    properties: dict[str, JsonValue]


class Patch(BaseModel):
    """A change that sets some properties of an existing entity.  A
    ``null`` value unsets its property."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["patch"] = "patch"
    type: str
    id: str
    properties: dict[str, JsonValue]


class Merge(BaseModel):
    """A change that sets some properties of an entity, and creates the
    entity when it does not exist.  The properties must include the
    identity.  A new entity must have each property that its type
    requires, or the change raises ``Unfit``."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["merge"] = "merge"
    type: str
    properties: dict[str, JsonValue]


class Delete(BaseModel):
    """A change that removes an entity, and each link from it and to
    it."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["delete"] = "delete"
    type: str
    id: str


class Join(BaseModel):
    """A change that adds a link."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["link"] = "link"
    source: Ref
    type: str
    target: Ref


class Part(BaseModel):
    """A change that removes a link."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["unlink"] = "unlink"
    source: Ref
    type: str
    target: Ref


Change = Annotated[Put | Patch | Merge | Delete | Join | Part, Field(discriminator="op")]
"""One change of a batch."""
