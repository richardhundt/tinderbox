"""Scope-enforced facade (`GatedKnowledge`) over a `Knowledge` instance.

    seen = GatedKnowledge(knowledge, await gate.scopes("Refund/support"))
    await seen.get("Order", "O-1")          # allowed with Order:read
    await seen.put("Order", {...})          # raises Refused without Order:write

Bridges `Gate` and `Knowledge` without coupling either piece to the other:
`Gate` evaluates `noun:verb` rules, `Knowledge` performs storage operations,
and this module maps each read and write operation to its required scopes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import JsonValue

from tinderbox.gate import READ, WRITE, Refused, Scopes
from tinderbox.knowledge import Change, Delete, Entity, Found, Join, Knowledge, Link, Merge, ParsedQuery, Part, Patch, Put, Ref

MARKS = "knowledge.marks"
"""Owned noun guarding knowledge-base marks (`knowledge.marks:read` /
`knowledge.marks:write`). Because it is dot-qualified, `*` grants do not cover
it (see `tinderbox.gate.Scope.allows`)."""

__all__ = ["GatedKnowledge", "MARKS", "Refused"]


class GatedKnowledge:
    """A `Knowledge` facade enforcing a fixed `Scopes` snapshot.

    Permitted operations delegate transparently to `knowledge`; disallowed
    operations raise `Refused` (a `PermissionError`) before touching the store
    so callers cannot probe the existence of unreadable types.

    Instantiate per request or per turn so revoked grants take effect
    immediately on subsequent calls.

    Args:
        knowledge: Underlying `Knowledge` instance.
        scopes: `Scopes` snapshot to enforce.

    Subclass hooks:
        Override `need` to customize denial handling, `check` to alter
        per-change scope requirements, or `readable` to control which types
        untyped searches span.
    """

    def __init__(self, knowledge: Knowledge, scopes: Scopes) -> None:
        self.knowledge = knowledge
        self.scopes = scopes
        self.ontology = knowledge.ontology
        """Full ontology schema; `GatedKnowledge` restricts access to entity data, not type definitions."""

    def need(self, verb: str, noun: str) -> None:
        """Require `verb` on `noun`, raising `Refused` if not permitted."""
        self.scopes.need(verb, noun)

    def readable(self) -> list[str]:
        """Return the ontology entity-type labels readable under `self.scopes`."""
        return [one.label for one in self.ontology.entity_types if self.scopes.allows(READ, one.label)]

    # -- reads -------------------------------------------------------------------------

    async def get(self, type: str, id: str) -> Entity:
        self.need(READ, type)
        return await self.knowledge.get(type, id)

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]:
        self.need(READ, type)
        return await self.knowledge.find(type, query)

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> list[Found]:
        """Search readable entity types for `text`.

        If `type` is given, requires `read` on that type. If `type` is `None`,
        searches all readable entity types and returns results merged in
        standard search order (descending score, then type, then ID).
        """
        if type is not None:
            self.need(READ, type)
            return await self.knowledge.search(text, type=type, limit=limit, least=least)
        readable = self.readable()
        if len(readable) == len(self.ontology.entity_types):
            return await self.knowledge.search(text, limit=limit, least=least)
        found = [one for label in readable for one in await self.knowledge.search(text, type=label, limit=limit, least=least)]
        return sorted(found, key=lambda one: (-one.score, one.entity.type, one.entity.id))[:limit]

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]:
        """Return links whose source and target types are both readable.

        Raises:
            Refused: If `source` or `target` names an unreadable entity type.
        """
        for end in (source, target):
            if end is not None:
                self.need(READ, end.type)
        found = await self.knowledge.links(source=source, type=type, target=target)
        return [link for link in found if self.scopes.allows(READ, link.source.type) and self.scopes.allows(READ, link.target.type)]

    async def neighbours(self, of: Ref, type: str, *, incoming: bool = False) -> list[Entity]:
        """Return readable neighbours of `of`, requiring `read` on `of.type`."""
        self.need(READ, of.type)
        found = await self.knowledge.neighbours(of, type, incoming=incoming)
        return [entity for entity in found if self.scopes.allows(READ, entity.type)]

    # -- writes ------------------------------------------------------------------------

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        """Atomically authorize and apply `changes` (and optional `mark`).

        Every change and mark is checked up front; if any check fails, `Refused`
        is raised before any mutation runs. Writing `mark` requires
        `knowledge.marks:write`.
        """
        for change in changes:
            self.check(change)
        if mark is not None:
            self.need(WRITE, MARKS)
        await self.knowledge.apply(changes, mark=mark)

    async def mark(self, name: str) -> JsonValue | None:
        """Return mark `name`, requiring `knowledge.marks:read`."""
        self.need(READ, MARKS)
        return await self.knowledge.mark(name)

    def check(self, change: Change) -> None:
        """Verify the scopes required by `change`.

        Entity mutations (`Put`, `Patch`, `Merge`, `Delete`) require `write` on
        `change.type`. Link mutations (`Join`, `Part`) belong to their source
        and require `write` on `change.source.type` plus `read` on
        `change.target.type`.

        Raises:
            Refused: If any required scope is missing.
            TypeError: If `change` is not a recognized change type.
        """
        if isinstance(change, (Put, Patch, Merge, Delete)):
            self.need(WRITE, change.type)
        elif isinstance(change, (Join, Part)):  # pyright: ignore[reportUnnecessaryIsInstance]
            self.need(WRITE, change.source.type)
            self.need(READ, change.target.type)
        else:
            raise TypeError(f"{change!r} is not a change")

    async def put(self, type: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Write an entity (requires `write` on `type`) and return it."""
        self.need(WRITE, type)
        return await self.knowledge.put(type, properties)

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Patch an entity and return the updated record (requires `write` and `read` on `type`).

        Because the full entity is returned, write-only callers must submit a
        `Patch` via `apply` instead.
        """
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
