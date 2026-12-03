"""The knowledge base: given an ontology, read and write entities and their
relationships.

That is all it knows (Richard, 2026-12-02: "given an ontology, let me read
and write entities and their relationships without having to project the
ontology into DDL statements and a fixed table-per-type schema").  It has
no log and no history, it knows no principal and no protocol, and where
the truth of a deployment lives is not its question.  What stands in front
of it, a gate for one, has the same methods: ``Knowledge``.

The ontology is kept in the store, with what was written under it.  A
knowledge base is made from a store and has that store's ontology;
``replace`` changes it, when everything that is there fits the new one.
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
"""The texts that a search looks at, at most."""

MISFITS = 20
"""The misfits that a refused ontology names, at most."""


class NoOntology(Exception):
    """The store was given no ontology, so it is not a knowledge base yet."""


class DoesNotFit(Unfit):
    """What a store has does not fit the ontology that was to replace its
    own.  ``misfits`` says what, for each entity and link."""

    def __init__(self, misfits: Sequence[str]) -> None:
        more = f", and {len(misfits) - MISFITS} more" if len(misfits) > MISFITS else ""
        super().__init__(f"what is there does not fit the ontology: {'; '.join(misfits[:MISFITS])}{more}")
        self.misfits = list(misfits)


class Knowledge(Protocol):
    """What a caller can ask of a knowledge base.  ``KnowledgeBase`` is
    one; so is anything that stands in front of one and gives the same
    answers to fewer callers."""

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
    """*text* as a search compares it: without marks on its letters, and
    with no difference between capitals and small letters.  Nothing here
    is of one language."""
    stripped = "".join(one for one in unicodedata.normalize("NFKD", text) if not unicodedata.combining(one))
    return stripped.casefold()


def trigrams(folded: str) -> list[str]:
    """Each run of three characters of *folded*, in order."""
    return [folded[at : at + 3] for at in range(len(folded) - 2)]


class KnowledgeBase:
    """Entities and their relationships, held to an ontology, in a store.

    Each method is a coroutine; the store's own calls run in a thread.  A
    subclass can change a step: ``fold`` and ``score`` are how a search
    compares, ``writes`` is how a batch of changes becomes what the store
    is asked.
    """

    def __init__(self, store: Store) -> None:
        """The knowledge base of *store*, with the ontology that the store
        keeps.  ``NoOntology`` for a store that was given none: ``create``
        gives it one."""
        document = store.ontology()
        if document is None:
            raise NoOntology("the store has no ontology: KnowledgeBase.create(store, ontology) gives it one")
        self.ontology = Ontology.model_validate(document)
        self.store = store

    @classmethod
    def create(cls, store: Store, ontology: Ontology) -> Self:
        """A knowledge base in a store that has no ontology yet."""
        if store.ontology() is not None:
            raise ValueError("the store has an ontology already; replace() changes it")
        store.set_ontology(ontology.model_dump(mode="json"))
        return cls(store)

    async def replace(self, ontology: Ontology) -> None:
        """Make *ontology* the ontology.  Each entity is held to it and
        kept as it says: compared by what its types now are, and searched
        by what is now text.  ``DoesNotFit``, with what does not fit, when
        an entity or a link has no place in it; then nothing changes."""
        await asyncio.to_thread(lambda: self.store.set_ontology(ontology.model_dump(mode="json"), self.refit(ontology)))
        self.ontology = ontology

    def refit(self, ontology: Ontology) -> list[Write]:
        """The writes that keep what is there as *ontology* says, or
        ``DoesNotFit``.  An entity of a type that is the same in both, with
        the same enumerations, is left as it is."""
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
        """The entity, or ``NotFound``."""
        self.ontology.entity_type(type)
        properties = await asyncio.to_thread(self.store.entity, Ref(type=type, id=id))
        if properties is None:
            raise NotFound(f"there is no {type} '{id}'")
        return Entity(type=type, id=id, properties=properties)

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]:
        """The entities of *type* that *query* asks for; with no query, the
        first fifty by their id."""
        selection = compiled(self.ontology, type, query if query is not None else ParsedQuery())
        rows = await asyncio.to_thread(self.store.entities, selection)
        chosen = selection.select
        return [
            Entity(type=ref.type, id=ref.id, properties=properties if chosen is None else {name: properties[name] for name in chosen if name in properties})
            for ref, properties in rows
        ]

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, least: float = 0.5) -> list[Found]:
        """The entities with a text property that has at least the share
        *least* of the trigrams of *text*, the best first.  A whole match
        has the score 1.  Capitals and marks on letters make no
        difference."""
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
        """How a text is compared in a search, when it is indexed and when
        it is asked for."""
        return fold(text)

    def score(self, wanted: Sequence[str], folded: str) -> float:
        """The share of the trigrams *wanted* that the text *folded* has."""
        have = set(trigrams(folded))
        return sum(one in have for one in wanted) / len(wanted)

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]:
        """The links by what is given of their source, type and target."""
        return await asyncio.to_thread(self.store.links, source, type, target)

    async def neighbours(self, of: Ref, type: str, *, incoming: bool = False) -> list[Entity]:
        """The entities one link of *type* away from *of*: its targets, or
        with *incoming* its sources."""
        found = await (self.links(target=of, type=type) if incoming else self.links(source=of, type=type))
        refs = [link.source if incoming else link.target for link in found]
        return [await self.get(ref.type, ref.id) for ref in refs]

    # -- writes ------------------------------------------------------------------------

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        """Make each of *changes*, in order, or none of them.  A change
        that does not fit the ontology is ``Unfit``, and one that names an
        entity that is not there is ``NotFound``; then nothing is
        written.

        *mark* is a name and a JSON document that is kept under it, in the
        same step as the changes: both, or neither.  The knowledge base
        does not read the document.  Whoever writes facts from somewhere
        else says there how far it has come."""
        await asyncio.to_thread(lambda: self.store.apply(self.writes(changes), mark))

    async def mark(self, name: str) -> JsonValue | None:
        """The document that was last kept under *name*, or ``None``."""
        return await asyncio.to_thread(self.store.mark, name)

    def writes(self, changes: Sequence[Change]) -> list[Write]:
        """What the store is asked for *changes*.  Each change is held to
        the ontology and to what the changes before it leave."""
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
        """The write of an entity of *type* with exactly *properties*, as
        *ontology* has it."""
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
        """Make an entity of *type*, or replace each property of the one
        that has this identity."""
        await self.apply([Put(type=type, properties=dict(properties))])
        return await self.get(type, str(properties[self.ontology.entity_type(type).identity.name]))

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Set some properties of an entity that is there; ``None`` unsets
        one."""
        await self.apply([Patch(type=type, id=id, properties=dict(properties))])
        return await self.get(type, id)

    async def delete(self, type: str, id: str) -> None:
        """Remove an entity, and each link from it and to it."""
        await self.apply([Delete(type=type, id=id)])

    async def link(self, source: Ref, type: str, target: Ref) -> None:
        """Join two entities that are there.  A link that is there already
        stays."""
        await self.apply([Join(source=source, type=type, target=target)])

    async def unlink(self, source: Ref, type: str, target: Ref) -> None:
        """Remove a link.  One that is not there is no error."""
        await self.apply([Part(source=source, type=type, target=target)])
