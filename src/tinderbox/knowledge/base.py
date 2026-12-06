"""Core ``KnowledgeBase`` implementation and ``Knowledge`` protocol.

Reads and writes typed entities and relationships against a persisted
``Ontology`` without projecting the ontology into DDL or a table-per-type
schema. Maintains no event log or history, and has no awareness of principals,
protocols, or where deployment truth resides. Access-control wrappers (such as
a gate) implement the same ``Knowledge`` protocol.

The underlying ``Store`` persists the ontology alongside the entities written
under it. ``KnowledgeBase`` loads that ontology on open, and ``replace`` updates
it atomically only if every existing entity and link conforms to the new
ontology.
"""

from __future__ import annotations

import asyncio
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any, Protocol, Self

from pydantic import JsonValue

from tinderbox.knowledge.model import Change, Delete, Entity, Join, Link, Merge, NotFoundError, Part, Patch, Put, Ref, SearchHit
from tinderbox.knowledge.ontology import Ontology, SchemaViolationError
from tinderbox.knowledge.query import ParsedQuery
from tinderbox.knowledge.selection import compile_query
from tinderbox.knowledge.store import AddLink, DropEntity, DropLink, SetEntity, Store, Write

CANDIDATES = 1000
"""Maximum number of candidate property texts examined during a trigram search."""

MISFITS = 20
"""Maximum number of violations included in an ``OntologyMigrationError`` error message."""


class NoOntologyError(Exception):
    """Raised when opening a store that does not yet contain a persisted ontology."""


class OntologyMigrationError(SchemaViolationError):
    """Raised when existing entities or links violate a replacement ontology.

    Attributes:
        misfits: Full list of non-conforming entities and links with reasons
            (the exception message is truncated after ``MISFITS`` entries).
    """

    def __init__(self, misfits: Sequence[str]) -> None:
        more = f", and {len(misfits) - MISFITS} more" if len(misfits) > MISFITS else ""
        super().__init__(f"what is there does not fit the ontology: {'; '.join(misfits[:MISFITS])}{more}")
        self.misfits = list(misfits)


class Knowledge(Protocol):
    """Async interface for reading and writing a knowledge base.

    Implemented by ``KnowledgeBase`` and by front-end wrappers (such as
    access-control gates) that expose the same operations to restricted callers.
    """

    ontology: Ontology

    async def get(self, type: str, id: str) -> Entity: ...

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]: ...

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, min_score: float = 0.5) -> list[SearchHit]: ...

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]: ...

    async def neighbours(self, entity: Ref, type: str, *, incoming: bool = False) -> list[Entity]: ...

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None: ...

    async def mark(self, name: str) -> JsonValue | None: ...

    async def put(self, type: str, properties: Mapping[str, JsonValue]) -> Entity: ...

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity: ...

    async def delete(self, type: str, id: str) -> None: ...

    async def link(self, source: Ref, type: str, target: Ref) -> None: ...

    async def unlink(self, source: Ref, type: str, target: Ref) -> None: ...


def fold(text: str) -> str:
    """Normalize *text* for search by stripping diacritics (NFKD) and case-folding.

    Language-independent.
    """
    stripped = "".join(one for one in unicodedata.normalize("NFKD", text) if not unicodedata.combining(one))
    return stripped.casefold()


def trigrams(folded: str) -> list[str]:
    """Return all overlapping trigrams (3-character substrings) of *folded*, in order."""
    return [folded[at : at + 3] for at in range(len(folded) - 2)]


class KnowledgeBase:
    """Ontology-validated entity and relationship store.

    All public I/O methods are async coroutines that execute synchronous
    ``Store`` calls in a worker thread.

    Subclass hooks:
        fold: Normalize text for trigram indexing and search.
        score: Compute the relevance score for a candidate text.
        writes: Compile a batch of ``Change`` operations into ``Store`` writes.
    """

    def __init__(self, store: Store) -> None:
        """Open a knowledge base backed by *store*, loading its persisted ontology.

        Args:
            store: Persistence backend containing an initialized ontology.

        Raises:
            NoOntologyError: If *store* has no ontology yet (use ``create`` to initialize one).
        """
        document = store.ontology()
        if document is None:
            raise NoOntologyError("the store has no ontology: KnowledgeBase.create(store, ontology) gives it one")
        self.ontology = Ontology.model_validate(document)
        self.store = store

    @classmethod
    def create(cls, store: Store, ontology: Ontology) -> Self:
        """Initialize a new knowledge base with *ontology* in an empty *store*.

        Raises:
            ValueError: If *store* already has an ontology (use ``replace`` to change it).
        """
        if store.ontology() is not None:
            raise ValueError("the store has an ontology already; replace() changes it")
        store.set_ontology(ontology.model_dump(mode="json"))
        return cls(store)

    async def replace(self, ontology: Ontology) -> None:
        """Replace the stored ontology with *ontology* after revalidating all data.

        Re-validates and re-indexes every entity under *ontology* so comparisons
        and trigram search reflect any updated property types. Persists the new
        ontology and rewritten entities atomically.

        Raises:
            OntologyMigrationError: If any existing entity or link violates *ontology*;
                nothing is modified.
        """
        await asyncio.to_thread(lambda: self.store.set_ontology(ontology.model_dump(mode="json"), self.refit(ontology)))
        self.ontology = ontology

    def refit(self, ontology: Ontology) -> list[Write]:
        """Build the store writes required to migrate existing entities to *ontology*.

        If *ontology* has identical enumerations to the current ontology,
        entities whose ``EntityType`` definition is unchanged are skipped.

        Returns:
            ``Write`` operations to rewrite affected entities.

        Raises:
            OntologyMigrationError: If any entity or link does not conform to *ontology*.
        """
        same = {one.label for one in ontology.entity_types if one in self.ontology.entity_types} if ontology.enumerations == self.ontology.enumerations else set()
        writes: list[Write] = []
        misfits: list[str] = []
        for ref in self.store.refs():
            if ref.type in same:
                continue
            try:
                write = self._set(ontology, ref.type, self.store.entity(ref) or {})
                if write.ref != ref:
                    raise SchemaViolationError(f"its identity would be '{write.ref.id}'")
            except SchemaViolationError as error:
                misfits.append(f"{ref.type} '{ref.id}': {error}")
            else:
                writes.append(write)
        for link in self.store.links(None, None, None):
            if not ontology.joins(link.source.type, link.type, link.target.type):
                misfits.append(f"no relationship '{link.type}' joins a {link.source.type} to a {link.target.type}, and {link.source.id} is joined to {link.target.id}")
        if len(misfits) > 0:
            raise OntologyMigrationError(misfits)
        return writes

    # -- reads -------------------------------------------------------------------------

    async def get(self, type: str, id: str) -> Entity:
        """Return the entity identified by *type* and *id*.

        Raises:
            SchemaViolationError: If *type* is not defined in the ontology.
            NotFoundError: If no matching entity exists.
        """
        self.ontology.entity_type(type)
        properties = await asyncio.to_thread(self.store.entity, Ref(type=type, id=id))
        if properties is None:
            raise NotFoundError(f"there is no {type} '{id}'")
        return Entity(type=type, id=id, properties=properties)

    async def find(self, type: str, query: ParsedQuery | None = None) -> list[Entity]:
        """Return entities of *type* matching *query*.

        If *query* is ``None``, returns the first 50 entities ordered by id.
        """
        selection = compile_query(self.ontology, type, query if query is not None else ParsedQuery())
        rows = await asyncio.to_thread(self.store.entities, selection)
        chosen = selection.select
        return [
            Entity(type=ref.type, id=ref.id, properties=properties if chosen is None else {name: properties[name] for name in chosen if name in properties})
            for ref, properties in rows
        ]

    async def search(self, text: str, *, type: str | None = None, limit: int = 20, min_score: float = 0.5) -> list[SearchHit]:
        """Search text properties by trigram overlap and return matches ranked best-first.

        Matching is case-insensitive with diacritics stripped. A score of ``1.0``
        means a single property contains every trigram of *text*.

        Args:
            text: Search string (must fold to at least three characters).
            type: Optional entity type label to restrict results.
            limit: Maximum number of matches to return.
            min_score: Minimum trigram overlap fraction required to include a match.

        Raises:
            SchemaViolationError: If *type* is given and not in the ontology.
            ValueError: If *text* folds to fewer than three characters.
        """
        if type is not None:
            self.ontology.entity_type(type)
        wanted = trigrams(self.fold(text))
        if len(wanted) == 0:
            raise ValueError("a search needs three characters or more")
        candidates = await asyncio.to_thread(self.store.candidates, sorted(set(wanted)), type, CANDIDATES)
        best: dict[Ref, float] = {}
        for candidate in candidates:
            score = self.score(wanted, candidate.text)
            if score >= min_score and score > best.get(candidate.ref, 0.0):
                best[candidate.ref] = score
        ranked = sorted(best.items(), key=lambda found: (-found[1], found[0].type, found[0].id))[:limit]
        return [SearchHit(entity=await self.get(ref.type, ref.id), score=score) for ref, score in ranked]

    def fold(self, text: str) -> str:
        """Normalize *text* for both search indexing and querying."""
        return fold(text)

    def score(self, wanted: Sequence[str], folded: str) -> float:
        """Return the fraction of *wanted* trigrams present in *folded*."""
        have = set(trigrams(folded))
        return sum(one in have for one in wanted) / len(wanted)

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]:
        """Return all links matching the provided *source*, *type*, and *target* filters."""
        return await asyncio.to_thread(self.store.links, source, type, target)

    async def neighbours(self, entity: Ref, type: str, *, incoming: bool = False) -> list[Entity]:
        """Return entities one *type* link away from *entity*.

        Returns outgoing targets by default, or incoming sources if *incoming* is ``True``.
        """
        found = await (self.links(target=entity, type=type) if incoming else self.links(source=entity, type=type))
        refs = [link.source if incoming else link.target for link in found]
        return [await self.get(ref.type, ref.id) for ref in refs]

    # -- writes ------------------------------------------------------------------------

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        """Atomically apply *changes* in order, optionally persisting *mark*.

        All changes and the optional mark commit in a single transaction, or
        nothing is written.

        Args:
            changes: Ordered sequence of mutations to validate and apply.
            mark: Optional ``(name, document)`` pair stored opaquely in the same
                transaction (for example, to record a sync consumer's read offset).

        Raises:
            SchemaViolationError: If any change violates the ontology.
            NotFoundError: If any change references a non-existent entity.
        """
        await asyncio.to_thread(lambda: self.store.apply(self.writes(changes), mark))

    async def mark(self, name: str) -> JsonValue | None:
        """Return the last JSON document persisted under *name*, or ``None`` if unset."""
        return await asyncio.to_thread(self.store.mark, name)

    def writes(self, changes: Sequence[Change]) -> list[Write]:
        """Compile *changes* into validated store ``Write`` operations.

        Validates each change against the ontology and against the intermediate
        state produced by earlier changes in the batch.

        Raises:
            SchemaViolationError: If any change violates the ontology.
            NotFoundError: If any change targets a non-existent entity.
        """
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
                        raise NotFoundError(f"there is no {change.type} '{change.id}'")
                    properties = {name: value for name, value in {**held, **change.properties}.items() if value is not None}
                elif isinstance(change, Merge):
                    # Merge incoming properties onto the existing entity (if any), looked up by identity.
                    identity = self.ontology.entity_type(change.type).identity.name
                    if identity not in properties:
                        raise SchemaViolationError(f"a merge of a {change.type} names its '{identity}'")
                    held = now(Ref(type=change.type, id=str(properties[identity])))
                    properties = {name: value for name, value in {**(held or {}), **change.properties}.items() if value is not None}
                write = self._set(self.ontology, change.type, properties)
                if isinstance(change, Patch) and write.ref.id != change.id:
                    raise SchemaViolationError(f"the identity of {change.type} '{change.id}' does not change")
                after[write.ref] = {name: cell.value for name, cell in write.cells.items()}
                writes.append(write)
            elif isinstance(change, Delete):
                ref = Ref(type=change.type, id=change.id)
                self.ontology.entity_type(change.type)
                if now(ref) is None:
                    raise NotFoundError(f"there is no {change.type} '{change.id}'")
                after[ref] = None
                writes.append(DropEntity(ref))
            else:
                link = Link(source=change.source, type=change.type, target=change.target)
                if not self.ontology.joins(link.source.type, link.type, link.target.type):
                    raise SchemaViolationError(f"no relationship '{link.type}' joins a {link.source.type} to a {link.target.type}")
                if isinstance(change, Join):
                    for end in (link.source, link.target):
                        if now(end) is None:
                            raise NotFoundError(f"there is no {end.type} '{end.id}'")
                writes.append(AddLink(link) if isinstance(change, Join) else DropLink(link))
        return writes

    def _set(self, ontology: Ontology, type: str, properties: Mapping[str, Any]) -> SetEntity:
        """Validate *properties* for *type* against *ontology* and build a ``SetEntity`` write."""
        entity_type = ontology.entity_type(type)
        cells, texts = {}, {}
        for name, value in properties.items():
            prop = entity_type.get_property(name)
            if prop is None:
                raise SchemaViolationError(f"'{name}' is not a property of '{type}'")
            cells[name] = ontology.cell(type, prop, value)
            if prop.type == "string":
                texts[name] = self.fold(str(value))
        missing = [one.name for one in entity_type.properties if (one.required or one.identity) and one.name not in cells]
        if len(missing) > 0:
            raise SchemaViolationError(f"a {type} has {', '.join(repr(name) for name in missing)}")
        return SetEntity(Ref(type=type, id=str(cells[entity_type.identity.name].value)), cells, texts)

    async def put(self, type: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Create an entity of *type*, or replace all properties of the existing entity with the same identity."""
        await self.apply([Put(type=type, properties=dict(properties))])
        return await self.get(type, str(properties[self.ontology.entity_type(type).identity.name]))

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue]) -> Entity:
        """Update selected properties on an existing entity; ``None`` values unset those properties."""
        await self.apply([Patch(type=type, id=id, properties=dict(properties))])
        return await self.get(type, id)

    async def delete(self, type: str, id: str) -> None:
        """Delete an entity along with all incoming and outgoing links."""
        await self.apply([Delete(type=type, id=id)])

    async def link(self, source: Ref, type: str, target: Ref) -> None:
        """Create a link between two existing entities (idempotent if the link already exists)."""
        await self.apply([Join(source=source, type=type, target=target)])

    async def unlink(self, source: Ref, type: str, target: Ref) -> None:
        """Remove a link between two entities (no-op if the link does not exist)."""
        await self.apply([Part(source=source, type=type, target=target)])
