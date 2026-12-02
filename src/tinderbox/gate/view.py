"""A knowledge base as some scopes let it be seen: the same methods, and
fewer answers.

    seen = Gated(knowledge, await gate.scopes("Refund/support"))
    await seen.get("Order", "O-1")          # with Order:read
    await seen.put("Order", {...})          # Refused, without Order:write

This module imports nothing of the knowledge base.  It is coupled to it by
the form of its data alone, and reads this much of it:

- of an entity and of each end of a link, its ``type``;
- of a change, its ``op``, and its ``type`` or the ``type`` of each end;
- of the ontology, the ``label`` of each entity type;
- of what a search finds, its ``score`` and its ``entity``.

Whatever has the methods of ``Behind`` can stand behind a gate, and a
``Gated`` can stand wherever a knowledge base is asked for.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from tinderbox.gate.scopes import READ, WRITE, Scopes


class Refused(PermissionError):
    """The scopes do not let this be done."""

    def __init__(self, verb: str, noun: str) -> None:
        super().__init__(f"no scope lets a caller {verb} {noun}: it takes {noun}:{verb}")
        self.verb = verb
        self.noun = noun


class Behind(Protocol):
    """What a gate stands in front of: the methods of a knowledge base.
    What goes in and what comes out is the knowledge base's, and is not
    named here."""

    ontology: Any

    async def get(self, type: str, id: str) -> Any: ...

    async def find(self, type: str, query: Any = None) -> Any: ...

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> Any: ...

    async def links(self, *, source: Any = None, type: str | None = None, target: Any = None) -> Any: ...

    async def neighbours(self, of: Any, type: str, *, incoming: bool = False) -> Any: ...

    async def apply(self, changes: Sequence[Any]) -> None: ...

    async def put(self, type: str, properties: Mapping[str, Any]) -> Any: ...

    async def patch(self, type: str, id: str, properties: Mapping[str, Any]) -> Any: ...

    async def delete(self, type: str, id: str) -> None: ...

    async def link(self, source: Any, type: str, target: Any) -> None: ...

    async def unlink(self, source: Any, type: str, target: Any) -> None: ...


class Gated:
    """A knowledge base, behind some scopes.

    What the scopes allow is answered by the knowledge base, as it would
    answer anyone.  What they do not is ``Refused``, a ``PermissionError``,
    before the knowledge base is asked: so a caller who may not read a type
    does not learn which of its entities there are.

    The scopes are the ones it was made with.  Make one for each request
    or each turn, so that a grant that is taken away is gone from the next.

    A subclass can change what a step takes: ``need`` refuses, ``check``
    says what a change takes, and ``readable`` which types a read with no
    type is of.
    """

    def __init__(self, knowledge: Behind, scopes: Scopes) -> None:
        self.knowledge = knowledge
        self.scopes = scopes
        self.ontology = knowledge.ontology
        """The whole ontology: which types there are is not kept from a
        caller, what is in them is."""

    def need(self, verb: str, noun: str) -> None:
        """``Refused``, unless the scopes let *verb* be done to *noun*."""
        if not self.scopes.allows(verb, noun):
            raise Refused(verb, noun)

    def readable(self) -> list[str]:
        """The entity types that the scopes let be read."""
        return [one.label for one in self.ontology.entity_types if self.scopes.allows(READ, one.label)]

    # -- reads -------------------------------------------------------------------------

    async def get(self, type: str, id: str) -> Any:
        self.need(READ, type)
        return await self.knowledge.get(type, id)

    async def find(self, type: str, query: Any = None) -> Any:
        self.need(READ, type)
        return await self.knowledge.find(type, query)

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> Any:
        """The search of a type that may be read.  With no type, the search
        of each type that may be read, in the one order of a search."""
        if type is not None:
            self.need(READ, type)
            return await self.knowledge.search(text, type=type, limit=limit, least=least)
        readable = self.readable()
        if len(readable) == len(self.ontology.entity_types):
            return await self.knowledge.search(text, limit=limit, least=least)
        found = [one for label in readable for one in await self.knowledge.search(text, type=label, limit=limit, least=least)]
        return sorted(found, key=lambda one: (-one.score, one.entity.type, one.entity.id))[:limit]

    async def links(self, *, source: Any = None, type: str | None = None, target: Any = None) -> Any:
        """The links of which both ends may be read.  An end that is named
        and may not be read is refused."""
        for end in (source, target):
            if end is not None:
                self.need(READ, end.type)
        found = await self.knowledge.links(source=source, type=type, target=target)
        return [link for link in found if self.scopes.allows(READ, link.source.type) and self.scopes.allows(READ, link.target.type)]

    async def neighbours(self, of: Any, type: str, *, incoming: bool = False) -> Any:
        """The neighbours that may be read, of an entity that may be read."""
        self.need(READ, of.type)
        found = await self.knowledge.neighbours(of, type, incoming=incoming)
        return [entity for entity in found if self.scopes.allows(READ, entity.type)]

    # -- writes ------------------------------------------------------------------------

    async def apply(self, changes: Sequence[Any]) -> None:
        """Each change, or none: one that is refused refuses the batch,
        before any is made."""
        for change in changes:
            self.check(change)
        await self.knowledge.apply(changes)

    def check(self, change: Any) -> None:
        """What *change* takes.  An entity is written by who may write its
        type.  A link is its source's: it is written by who may write the
        type of its source and read the type of its target."""
        if change.op in ("put", "patch", "delete"):
            self.need(WRITE, change.type)
        elif change.op in ("link", "unlink"):
            self.need(WRITE, change.source.type)
            self.need(READ, change.target.type)
        else:
            raise TypeError(f"{change!r} is not a change")

    async def put(self, type: str, properties: Mapping[str, Any]) -> Any:
        """A write.  What comes back is what was written."""
        self.need(WRITE, type)
        return await self.knowledge.put(type, properties)

    async def patch(self, type: str, id: str, properties: Mapping[str, Any]) -> Any:
        """A write and a read: the whole entity comes back.  Who may write
        and not read sends the patch in a batch."""
        self.need(WRITE, type)
        self.need(READ, type)
        return await self.knowledge.patch(type, id, properties)

    async def delete(self, type: str, id: str) -> None:
        self.need(WRITE, type)
        await self.knowledge.delete(type, id)

    async def link(self, source: Any, type: str, target: Any) -> None:
        self.need(WRITE, source.type)
        self.need(READ, target.type)
        await self.knowledge.link(source, type, target)

    async def unlink(self, source: Any, type: str, target: Any) -> None:
        self.need(WRITE, source.type)
        self.need(READ, target.type)
        await self.knowledge.unlink(source, type, target)
