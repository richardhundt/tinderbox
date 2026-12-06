"""The knowledge base: given an ontology, read and write entities and their
relationships.

That is all it knows (Richard, 2026-12-02: "given an ontology, let me read
and write entities and their relationships without having to project the
ontology into DDL statements and a fixed table-per-type schema").  It does
not have a log or a history, and it does not know a principal or a
protocol.  It does not decide where the truth of a deployment lives.  A
piece that stands in front of it, such as a gate, has the same methods,
which ``Knowledge`` declares.

The store keeps the ontology, together with the entities written under it.
A knowledge base is created from a store and has that store's ontology.
``replace`` changes the ontology, but only when everything in the store
fits the new one.
"""

from __future__ import annotations

import asyncio
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any, Protocol, Self

from pydantic import JsonValue

from tinderbox.knowledge.model import Change, Delete, Entity, Found, Join, Link, Merge, NotFound, Part, Patch, Put, Ref
from tinderbox.knowledge.ontology import Ontology, Unfit
from tinderbox.knowledge.query import ParsedQuery
from tinderbox.knowledge.selection import compiled
from tinderbox.knowledge.store import AddLink, DropEntity, DropLink, SetEntity, Store, Write

CANDIDATES = 1000
"""The largest number of texts that a search looks at."""

MISFITS = 20
"""The largest number of misfits that the message of ``DoesNotFit``
names."""


class NoOntology(Exception):
    """Raised when no ontology has been set in the store, so the store is
    not a knowledge base yet."""


class DoesNotFit(Unfit):
    """Raised when the store's entities or links do not fit the ontology
    that was to replace the store's own.  ``misfits`` lists each entity and
    link that does not fit, and why."""

    def __init__(self, misfits: Sequence[str]) -> None:
        more = f", and {len(misfits) - MISFITS} more" if len(misfits) > MISFITS else ""
        super().__init__(f"what is there does not fit the ontology: {'; '.join(misfits[:MISFITS])}{more}")
        self.misfits = list(misfits)


class Knowledge(Protocol):
    """The methods that a caller can call on a knowledge base.
    ``KnowledgeBase`` implements them.  So does any piece that stands in
    front of a knowledge base and gives the same answers to fewer
    callers."""

    ontology: Ontology

    async def get(self, type: str, id: str) -> Entity: ...

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]: ...

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> list[Found]: ...

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]: ...

    async def neighbours(self, of: Ref, type: str, *, incoming: bool = False) -> list[Entity]: ...

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None: ...

    async def mark(self, name: str) -> JsonValue | None: ...

    async def put(self, type: str, properties: Mapping[str, JsonValue]) -> Entity: ...

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity: ...

    async def delete(self, type: str, id: str) -> None: ...

    async def link(self, source: Ref, type: str, target: Ref) -> None: ...

    async def unlink(self, source: Ref, type: str, target: Ref) -> None: ...


def fold(text: str) -> str:
    """Return *text* as a search compares it: with the marks removed from
    its letters, and case-folded.  The folding does not depend on any
    language."""
    stripped = "".join(one for one in unicodedata.normalize("NFKD", text) if not unicodedata.combining(one))
    return stripped.casefold()


def trigrams(folded: str) -> list[str]:
    """Each run of three characters of *folded*, in order."""
    return [folded[at : at + 3] for at in range(len(folded) - 2)]


class KnowledgeBase:
    """Entities and their relationships, held to an ontology, in a store.

    Each method is a coroutine, and the store's own calls run in a thread.
    A subclass can override a step.  ``fold`` and ``score`` decide how a
    search compares texts, and ``writes`` turns a batch of changes into the
    writes that the store applies.
    """

    def __init__(self, store: Store) -> None:
        """Open the knowledge base of *store*, with the ontology that the
        store keeps.  Raises ``NoOntology`` when the store does not have an
        ontology; ``create`` sets one."""
        document = store.ontology()
        if document is None:
            raise NoOntology("the store has no ontology: KnowledgeBase.create(store, ontology) gives it one")
        self.ontology = Ontology.model_validate(document)
        self.store = store

    @classmethod
    def create(cls, store: Store, ontology: Ontology) -> Self:
        """Create a knowledge base with *ontology* in a store that does
        not have an ontology yet."""
        if store.ontology() is not None:
            raise ValueError("the store has an ontology already; replace() changes it")
        store.set_ontology(ontology.model_dump(mode="json"))
        return cls(store)

    async def replace(self, ontology: Ontology) -> None:
        """Make *ontology* the knowledge base's ontology.  The knowledge
        base checks each entity against *ontology* and writes it again as
        *ontology* says, so that each value is compared by its new type and
        searched when its property is now text.  When an entity or a link
        does not fit *ontology*, ``replace`` raises ``DoesNotFit``, which
        lists each misfit, and nothing changes."""
        await asyncio.to_thread(lambda: self.store.set_ontology(ontology.model_dump(mode="json"), self.refit(ontology)))
        self.ontology = ontology

    def refit(self, ontology: Ontology) -> list[Write]:
        """Return the writes that rewrite the store's entities as
        *ontology* says, or raise ``DoesNotFit``.  When both ontologies
        have the same enumerations, ``refit`` skips each entity whose type
        is the same in both."""
        same = {one.label for one in ontology.entity_types if one in self.ontology.entity_types} if ontology.enumerations == self.ontology.enumerations else set()
        writes: list[Write] = []
        misfits: list[str] = []
        for ref in self.store.refs():
            if ref.type in same:
                continue
            try:
                write = self._set(ontology, ref.type, self.store.entity(ref) or {})
                if write.ref != ref:
                    raise Unfit(f"its identity would be '{write.ref.id}'")
            except Unfit as error:
                misfits.append(f"{ref.type} '{ref.id}': {error}")
            else:
                writes.append(write)
        for link in self.store.links(None, None, None):
            if not ontology.joins(link.source.type, link.type, link.target.type):
                misfits.append(f"no relationship '{link.type}' joins a {link.source.type} to a {link.target.type}, and {link.source.id} is joined to {link.target.id}")
        if len(misfits) > 0:
            raise DoesNotFit(misfits)
        return writes

    # -- reads -------------------------------------------------------------------------

    async def get(self, type: str, id: str) -> Entity:
        """Return the entity, or raise ``NotFound``."""
        self.ontology.entity_type(type)
        properties = await asyncio.to_thread(self.store.entity, Ref(type=type, id=id))
        if properties is None:
            raise NotFound(f"there is no {type} '{id}'")
        return Entity(type=type, id=id, properties=properties)

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]:
        """Return the entities of *type* that *query* selects.  Without a
        query, return the first fifty by their id."""
        selection = compiled(self.ontology, type, query if query is not None else ParsedQuery())
        rows = await asyncio.to_thread(self.store.entities, selection)
        chosen = selection.select
        return [
            Entity(type=ref.type, id=ref.id, properties=properties if chosen is None else {name: properties[name] for name in chosen if name in properties})
            for ref, properties in rows
        ]

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> list[Found]:
        """Return the entities with a text property that has at least the
        share *least* of the trigrams of *text*, the best first.  A whole
        match has the score 1.  The search is case-insensitive and ignores
        marks on letters."""
        if type is not None:
            self.ontology.entity_type(type)
        wanted = trigrams(self.fold(text))
        if len(wanted) == 0:
            raise ValueError("a search needs three characters or more")
        candidates = await asyncio.to_thread(self.store.candidates, sorted(set(wanted)), type, CANDIDATES)
        best: dict[Ref, float] = {}
        for candidate in candidates:
            score = self.score(wanted, candidate.text)
            if score >= least and score > best.get(candidate.ref, 0.0):
                best[candidate.ref] = score
        ranked = sorted(best.items(), key=lambda found: (-found[1], found[0].type, found[0].id))[:limit]
        return [Found(entity=await self.get(ref.type, ref.id), score=score) for ref, score in ranked]

    def fold(self, text: str) -> str:
        """Fold *text* for a search.  The knowledge base calls this both
        when it indexes a text and when it searches for one."""
        return fold(text)

    def score(self, wanted: Sequence[str], folded: str) -> float:
        """Return the share of the trigrams *wanted* that the text
        *folded* has."""
        have = set(trigrams(folded))
        return sum(one in have for one in wanted) / len(wanted)

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]:
        """Return the links that match each of *source*, *type* and
        *target* that is given."""
        return await asyncio.to_thread(self.store.links, source, type, target)

    async def neighbours(self, of: Ref, type: str, *, incoming: bool = False) -> list[Entity]:
        """Return the entities one link of *type* away from *of*: its
        targets, or, with *incoming*, its sources."""
        found = await (self.links(target=of, type=type) if incoming else self.links(source=of, type=type))
        refs = [link.source if incoming else link.target for link in found]
        return [await self.get(ref.type, ref.id) for ref in refs]

    # -- writes ------------------------------------------------------------------------

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        """Apply each of *changes* in order, or none of them.  A change
        that does not fit the ontology raises ``Unfit``, and a change that
        names an entity that does not exist raises ``NotFound``.  In either
        case the knowledge base does not write anything.

        *mark* is a name and a JSON document that the store keeps under
        that name, in the same transaction as the changes: both are
        written, or neither is.  The knowledge base does not read the
        document.  A writer that copies facts from another source records
        in the mark how far it has read in that source."""
        await asyncio.to_thread(lambda: self.store.apply(self.writes(changes), mark))

    async def mark(self, name: str) -> JsonValue | None:
        """Return the document that was last kept under *name*, or
        ``None``."""
        return await asyncio.to_thread(self.store.mark, name)

    def writes(self, changes: Sequence[Change]) -> list[Write]:
        """Return the store's writes for *changes*.  The method checks
        each change against the ontology and against the state that the
        changes before it leave."""
        after: dict[Ref, dict[str, JsonValue] | None] = {}

        def now(ref: Ref) -> dict[str, JsonValue] | None:
            if ref not in after:
                after[ref] = self.store.entity(ref)
            return after[ref]

        writes: list[Write] = []
        for change in changes:
            if isinstance(change, (Put, Patch, Merge)):
                properties = dict(change.properties)
                if isinstance(change, Patch):
                    held = now(Ref(type=change.type, id=change.id))
                    if held is None:
                        raise NotFound(f"there is no {change.type} '{change.id}'")
                    properties = {name: value for name, value in {**held, **change.properties}.items() if value is not None}
                elif isinstance(change, Merge):
                    # What the entity has, when it is there, with what the change sets; the identity names which one.
                    identity = self.ontology.entity_type(change.type).identity.name
                    if identity not in properties:
                        raise Unfit(f"a merge of a {change.type} names its '{identity}'")
                    held = now(Ref(type=change.type, id=str(properties[identity])))
                    properties = {name: value for name, value in {**(held or {}), **change.properties}.items() if value is not None}
                write = self._set(self.ontology, change.type, properties)
                if isinstance(change, Patch) and write.ref.id != change.id:
                    raise Unfit(f"the identity of {change.type} '{change.id}' does not change")
                after[write.ref] = {name: cell.value for name, cell in write.cells.items()}
                writes.append(write)
            elif isinstance(change, Delete):
                ref = Ref(type=change.type, id=change.id)
                self.ontology.entity_type(change.type)
                if now(ref) is None:
                    raise NotFound(f"there is no {change.type} '{change.id}'")
                after[ref] = None
                writes.append(DropEntity(ref))
            else:
                link = Link(source=change.source, type=change.type, target=change.target)
                if not self.ontology.joins(link.source.type, link.type, link.target.type):
                    raise Unfit(f"no relationship '{link.type}' joins a {link.source.type} to a {link.target.type}")
                if isinstance(change, Join):
                    for end in (link.source, link.target):
                        if now(end) is None:
                            raise NotFound(f"there is no {end.type} '{end.id}'")
                writes.append(AddLink(link) if isinstance(change, Join) else DropLink(link))
        return writes

    def _set(self, ontology: Ontology, type: str, properties: Mapping[str, Any]) -> SetEntity:
        """Return the write that sets an entity of *type* to exactly
        *properties*, checked against *ontology*."""
        entity_type = ontology.entity_type(type)
        cells, texts = {}, {}
        for name, value in properties.items():
            described = entity_type.named(name)
            if described is None:
                raise Unfit(f"'{name}' is not a property of '{type}'")
            cells[name] = ontology.cell(type, described, value)
            if described.type == "string":
                texts[name] = self.fold(str(value))
        missing = [one.name for one in entity_type.properties if (one.required or one.identity) and one.name not in cells]
        if len(missing) > 0:
            raise Unfit(f"a {type} has {', '.join(repr(name) for name in missing)}")
        return SetEntity(Ref(type=type, id=str(cells[entity_type.identity.name].value)), cells, texts)

    async def put(self, type: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Create an entity of *type*, or replace all properties of the
        existing entity that has this identity."""
        await self.apply([Put(type=type, properties=dict(properties))])
        return await self.get(type, str(properties[self.ontology.entity_type(type).identity.name]))

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Set some properties of an existing entity.  A ``None`` value
        unsets its property."""
        await self.apply([Patch(type=type, id=id, properties=dict(properties))])
        return await self.get(type, id)

    async def delete(self, type: str, id: str) -> None:
        """Remove an entity, and each link from it and to it."""
        await self.apply([Delete(type=type, id=id)])

    async def link(self, source: Ref, type: str, target: Ref) -> None:
        """Link two existing entities.  When the link exists already, the
        call does not add a second one."""
        await self.apply([Join(source=source, type=type, target=target)])

    async def unlink(self, source: Ref, type: str, target: Ref) -> None:
        """Remove a link.  Removing a link that does not exist is not an
        error."""
        await self.apply([Part(source=source, type=type, target=target)])
