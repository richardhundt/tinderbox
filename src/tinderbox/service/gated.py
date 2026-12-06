"""A knowledge base as some scopes let a caller see it: the same methods,
with fewer answers.

    seen = GatedKnowledge(knowledge, await gate.scopes("Refund/support"))
    await seen.get("Order", "O-1")          # with Order:read
    await seen.put("Order", {...})          # Refused, without Order:write

This is where the gate and the knowledge base meet.  Neither piece knows
the other.  The gate answers whether a verb may be done to a noun, the
knowledge base reads and writes, and this module decides which scopes a
read or a write needs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import JsonValue

from tinderbox.gate import READ, WRITE, Refused, Scopes
from tinderbox.knowledge import Change, Delete, Entity, Found, Join, Knowledge, Link, Merge, ParsedQuery, Part, Patch, Put, Ref

MARKS = "knowledge.marks"
"""The noun of a mark.  Reading a mark needs ``knowledge.marks:read``, and
keeping one with a batch needs ``knowledge.marks:write``.  It is the
knowledge base's own noun, not an entity type, so a ``*`` for the noun
does not reach it (``tinderbox.gate.Scope.allows``)."""

__all__ = ["GatedKnowledge", "MARKS", "Refused"]


class GatedKnowledge:
    """A knowledge base, behind some scopes.

    The knowledge base answers what the scopes allow, as it would answer
    anyone.  For what the scopes do not allow, ``GatedKnowledge`` raises
    ``Refused``, a ``PermissionError``, before it calls the knowledge base.
    So a caller who may not read a type does not learn which entities of
    that type exist.

    The scopes are the ones that the object was created with.  Create one
    for each request or each turn, so that a revoked grant no longer
    applies from the next request or turn on.

    A subclass can override a step: ``need`` raises ``Refused``, ``check``
    decides which scopes a change needs, and ``readable`` decides which
    types a read without a type covers.
    """

    def __init__(self, knowledge: Knowledge, scopes: Scopes) -> None:
        self.knowledge = knowledge
        self.scopes = scopes
        self.ontology = knowledge.ontology
        """The whole ontology.  ``GatedKnowledge`` does not hide from a
        caller which types exist, only what is in them."""

    def need(self, verb: str, noun: str) -> None:
        """Raise ``Refused`` unless the scopes allow *verb* on *noun*."""
        self.scopes.need(verb, noun)

    def readable(self) -> list[str]:
        """Return the entity types that the scopes allow a caller to
        read."""
        return [one.label for one in self.ontology.entity_types if self.scopes.allows(READ, one.label)]

    # -- reads -------------------------------------------------------------------------

    async def get(self, type: str, id: str) -> Entity:
        self.need(READ, type)
        return await self.knowledge.get(type, id)

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]:
        self.need(READ, type)
        return await self.knowledge.find(type, query)

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> list[Found]:
        """Search a type that the caller may read.  Without a type, search
        each type that the caller may read, and return the results in the
        same order as any search."""
        if type is not None:
            self.need(READ, type)
            return await self.knowledge.search(text, type=type, limit=limit, least=least)
        readable = self.readable()
        if len(readable) == len(self.ontology.entity_types):
            return await self.knowledge.search(text, limit=limit, least=least)
        found = [one for label in readable for one in await self.knowledge.search(text, type=label, limit=limit, least=least)]
        return sorted(found, key=lambda one: (-one.score, one.entity.type, one.entity.id))[:limit]

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]:
        """Return the links whose ends the caller may both read.  When the
        caller names an end of a type that it may not read, raise
        ``Refused``."""
        for end in (source, target):
            if end is not None:
                self.need(READ, end.type)
        found = await self.knowledge.links(source=source, type=type, target=target)
        return [link for link in found if self.scopes.allows(READ, link.source.type) and self.scopes.allows(READ, link.target.type)]

    async def neighbours(self, of: Ref, type: str, *, incoming: bool = False) -> list[Entity]:
        """Return the neighbours that the caller may read, of an entity
        that the caller may read."""
        self.need(READ, of.type)
        found = await self.knowledge.neighbours(of, type, incoming=incoming)
        return [entity for entity in found if self.scopes.allows(READ, entity.type)]

    # -- writes ------------------------------------------------------------------------

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        """Apply each change, or none of them.  When one change is
        refused, the whole batch is refused before any change is applied.
        Keeping a mark needs the scope to write marks."""
        for change in changes:
            self.check(change)
        if mark is not None:
            self.need(WRITE, MARKS)
        await self.knowledge.apply(changes, mark=mark)

    async def mark(self, name: str) -> JsonValue | None:
        """Return a mark.  Reading it needs the scope to read marks."""
        self.need(READ, MARKS)
        return await self.knowledge.mark(name)

    def check(self, change: Change) -> None:
        """Check the scopes that *change* needs.  Writing an entity needs
        a scope to write its type.  A link belongs to its source, so
        writing a link needs a scope to write its source's type and a
        scope to read its target's type."""
        if isinstance(change, (Put, Patch, Merge, Delete)):
            self.need(WRITE, change.type)
        elif isinstance(change, (Join, Part)):  # pyright: ignore[reportUnnecessaryIsInstance]
            self.need(WRITE, change.source.type)
            self.need(READ, change.target.type)
        else:
            raise TypeError(f"{change!r} is not a change")

    async def put(self, type: str, properties: Mapping[str, JsonValue]) -> Entity:
        """A write.  The result is the entity as written."""
        self.need(WRITE, type)
        return await self.knowledge.put(type, properties)

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity:
        """A write and a read, because the call returns the whole entity.
        A caller who may write a type but not read it sends the patch in a
        batch instead."""
        self.need(WRITE, type)
        self.need(READ, type)
        return await self.knowledge.patch(type, id, properties)

    async def delete(self, type: str, id: str) -> None:
        self.need(WRITE, type)
        await self.knowledge.delete(type, id)

    async def link(self, source: Ref, type: str, target: Ref) -> None:
        self.need(WRITE, source.type)
        self.need(READ, target.type)
        await self.knowledge.link(source, type, target)

    async def unlink(self, source: Ref, type: str, target: Ref) -> None:
        self.need(WRITE, source.type)
        self.need(READ, target.type)
        await self.knowledge.unlink(source, type, target)
