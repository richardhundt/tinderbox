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
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol, Self

from pydantic import JsonValue

from tinderbox.knowledge.model import (
    DEFAULT_SCOPE,
    AuthorityError,
    AuthorityTier,
    Change,
    Delete,
    Entity,
    EntityVersion,
    Grounding,
    Join,
    Link,
    Merge,
    NotFoundError,
    Part,
    Patch,
    Put,
    ReachableHit,
    RecordStatus,
    Ref,
    SearchHit,
    encode_grounding,
    validate_scope,
)
from tinderbox.knowledge.ontology import Ontology, SchemaViolationError
from tinderbox.knowledge.query import ParsedQuery
from tinderbox.knowledge.selection import compile_query
from tinderbox.knowledge.store import AddLink, DropEntity, DropLink, SetEntity, Store, Write

DEFAULT_SILVER_TTL = timedelta(days=30)
"""Default re-verification valid-time TTL applied when promoting a record to ``silver``."""


def _iso_utc(dt: datetime | None = None) -> str:
    ts = (dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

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

    async def find(self, type: str, query: ParsedQuery | None = None, *, scopes: Sequence[str] | None = None) -> list[Entity]: ...

    async def search(
        self,
        text: str,
        *,
        type: str | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 20,
        min_score: float = 0.5,
    ) -> list[SearchHit]: ...

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]: ...

    async def neighbours(
        self,
        entity: Ref,
        type: str,
        *,
        incoming: bool = False,
        scopes: Sequence[str] | None = None,
    ) -> list[Entity]: ...

    async def reachable(
        self,
        entity: Ref,
        types: str | Sequence[str] | None = None,
        *,
        incoming: bool = False,
        max_depth: int | None = None,
        scopes: Sequence[str] | None = None,
    ) -> list[ReachableHit]: ...

    async def list_scopes(self, type: str | None = None) -> list[str]: ...

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None: ...

    async def mark(self, name: str) -> JsonValue | None: ...

    async def put(self, type: str, properties: Mapping[str, JsonValue], *, scope: str | None = None) -> Entity: ...

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue], *, scope: str | None = None) -> Entity: ...

    async def delete(self, type: str, id: str) -> None: ...

    async def link(self, source: Ref, type: str, target: Ref) -> None: ...

    async def unlink(self, source: Ref, type: str, target: Ref) -> None: ...

    async def history(self, type: str, id: str) -> list[EntityVersion]: ...

    async def at(self, type: str, id: str, *, valid_at: str | None = None, recorded_at: str | None = None) -> EntityVersion: ...

    async def find_versions(
        self,
        type: str,
        *,
        tier: AuthorityTier | None = None,
        min_tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        valid_at: str | None = None,
        recorded_at: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EntityVersion]: ...

    async def history_since(
        self,
        after_seq: int = 0,
        *,
        types: Sequence[str] | None = None,
        tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 100,
    ) -> list[EntityVersion]: ...

    async def promote(
        self,
        type: str,
        id: str,
        *,
        tier: AuthorityTier,
        actor: str,
        grounding: Grounding | str | None = None,
        valid_to: str | None = None,
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        allow_gold: bool = False,
    ) -> EntityVersion: ...

    async def revoke(
        self,
        type: str,
        id: str,
        *,
        actor: str,
        reason: str | None = None,
        superseded_by: str | None = None,
        valid_to: str | None = None,
    ) -> EntityVersion: ...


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
        prev_semantic = {one.label: one.without_extensions() for one in self.ontology.entity_types}
        same = (
            {one.label for one in ontology.entity_types if prev_semantic.get(one.label) == one.without_extensions()}
            if ontology.enumerations == self.ontology.enumerations
            else set()
        )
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

    @staticmethod
    def _normalize_scopes(scopes: Sequence[str] | None) -> tuple[str, ...] | None:
        if scopes is None:
            return None
        return tuple(dict.fromkeys(validate_scope(one) for one in scopes))

    async def get(self, type: str, id: str) -> Entity:
        """Return the entity identified by *type* and *id*.

        Raises:
            SchemaViolationError: If *type* is not defined in the ontology.
            NotFoundError: If no matching entity exists.
        """
        self.ontology.entity_type(type)
        ref = Ref(type=type, id=id)

        def _fetch() -> tuple[dict[str, JsonValue] | None, str | None]:
            props = self.store.entity(ref)
            if props is None:
                return None, None
            return props, self.store.entity_scope(ref)

        properties, scope = await asyncio.to_thread(_fetch)
        if properties is None:
            raise NotFoundError(f"there is no {type} '{id}'")
        return Entity(type=type, id=id, properties=properties, scope=scope or DEFAULT_SCOPE)

    async def find(
        self,
        type: str,
        query: ParsedQuery | None = None,
        *,
        scopes: Sequence[str] | None = None,
    ) -> list[Entity]:
        """Return entities of *type* matching *query* and optional *scopes*.

        If *query* is ``None``, returns the first 50 entities ordered by id.
        """
        norm_scopes = self._normalize_scopes(scopes)
        selection = compile_query(self.ontology, type, query if query is not None else ParsedQuery(), scopes=norm_scopes)

        def _fetch() -> list[tuple[Ref, dict[str, JsonValue], str]]:
            rows = self.store.entities(selection)
            return [(ref, props, self.store.entity_scope(ref) or DEFAULT_SCOPE) for ref, props in rows]

        rows = await asyncio.to_thread(_fetch)
        chosen = selection.select
        return [
            Entity(
                type=ref.type,
                id=ref.id,
                properties=properties if chosen is None else {name: properties[name] for name in chosen if name in properties},
                scope=scope,
            )
            for ref, properties, scope in rows
        ]

    async def search(
        self,
        text: str,
        *,
        type: str | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 20,
        min_score: float = 0.5,
    ) -> list[SearchHit]:
        """Search text properties by trigram overlap and return matches ranked best-first.

        Matching is case-insensitive with diacritics stripped. A score of ``1.0``
        means a single property contains every trigram of *text*.

        Args:
            text: Search string (must fold to at least three characters).
            type: Optional entity type label to restrict results.
            scopes: Optional entity scopes to restrict results.
            limit: Maximum number of matches to return.
            min_score: Minimum trigram overlap fraction required to include a match.

        Raises:
            SchemaViolationError: If *type* is given and not in the ontology.
            ValueError: If *text* folds to fewer than three characters or any scope is blank.
        """
        if type is not None:
            self.ontology.entity_type(type)
        norm_scopes = self._normalize_scopes(scopes)
        wanted = trigrams(self.fold(text))
        if len(wanted) == 0:
            raise ValueError("a search needs three characters or more")
        if norm_scopes is not None and len(norm_scopes) == 0:
            return []
        candidates = await asyncio.to_thread(
            lambda: self.store.candidates(sorted(set(wanted)), type, CANDIDATES, scopes=norm_scopes)
        )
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

    async def neighbours(
        self,
        entity: Ref,
        type: str,
        *,
        incoming: bool = False,
        scopes: Sequence[str] | None = None,
    ) -> list[Entity]:
        """Return entities one *type* link away from *entity*.

        Returns outgoing targets by default, or incoming sources if *incoming* is ``True``.
        When *scopes* is provided, includes only neighbouring entities whose scope is in *scopes*.
        """
        norm_scopes = self._normalize_scopes(scopes)
        found = await (self.links(target=entity, type=type) if incoming else self.links(source=entity, type=type))
        refs = [link.source if incoming else link.target for link in found]
        entities = [await self.get(ref.type, ref.id) for ref in refs]
        if norm_scopes is not None:
            allowed = set(norm_scopes)
            return [one for one in entities if one.scope in allowed]
        return entities

    async def reachable(
        self,
        entity: Ref,
        types: str | Sequence[str] | None = None,
        *,
        incoming: bool = False,
        max_depth: int | None = None,
        scopes: Sequence[str] | None = None,
        allowed_types: Sequence[str] | None = None,
    ) -> list[ReachableHit]:
        """Return entities reachable from *entity* across one or more links, ordered by shortest hop depth.

        Args:
            entity: Starting entity reference (never included in results).
            types: Optional relationship type name or sequence of relationship type names to follow.
                When ``None``, follows all relationship types.
            incoming: Follow incoming links when ``True``; outgoing links by default.
            max_depth: Optional maximum hop count (``>= 1``). ``None`` traverses the full closure.
            scopes: Optional entity scopes bounding traversal and results.
            allowed_types: Optional entity type labels bounding traversal and results.
        """
        norm_scopes = self._normalize_scopes(scopes)
        rel_types: tuple[str, ...] | None
        if types is None:
            rel_types = None
        elif isinstance(types, str):
            rel_types = (types,)
        else:
            rel_types = tuple(types)
        if max_depth is not None and max_depth < 1:
            raise ValueError("max_depth must be at least 1")
        hits = await asyncio.to_thread(
            lambda: self.store.reachable(
                entity,
                rel_types,
                incoming=incoming,
                max_depth=max_depth,
                scopes=norm_scopes,
                allowed_types=allowed_types,
            )
        )
        return [ReachableHit(entity=await self.get(ref.type, ref.id), depth=depth) for ref, depth in hits]

    async def list_scopes(self, type: str | None = None) -> list[str]:
        """Return sorted distinct entity scopes present in the store, optionally restricted to *type*."""
        if type is not None:
            self.ontology.entity_type(type)
        return await asyncio.to_thread(self.store.list_scopes, type)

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
        now_dt = datetime.now(timezone.utc)
        for change in changes:
            if isinstance(change, (Put, Patch, Merge)):
                et = self.ontology.entity_type(change.type)
                properties = dict(change.properties)
                held: dict[str, JsonValue] | None = None
                if isinstance(change, Patch):
                    held = now(Ref(type=change.type, id=change.id))
                    if held is None:
                        raise NotFoundError(f"there is no {change.type} '{change.id}'")
                    properties = {name: value for name, value in {**held, **change.properties}.items() if value is not None}
                elif isinstance(change, Merge):
                    # Merge incoming properties onto the existing entity (if any), looked up by identity.
                    identity = et.identity.name
                    if identity not in properties:
                        raise SchemaViolationError(f"a merge of a {change.type} names its '{identity}'")
                    held = now(Ref(type=change.type, id=str(properties[identity])))
                    properties = {name: value for name, value in {**(held or {}), **change.properties}.items() if value is not None}
                else:
                    identity = et.identity.name
                    if identity in properties:
                        held = now(Ref(type=change.type, id=str(properties[identity])))

                is_new = held is None
                eff_tier: AuthorityTier | None = change.tier
                if eff_tier is None and is_new:
                    eff_tier = et.default_tier
                eff_valid_to: str | None = change.valid_to
                if eff_valid_to is None and is_new:
                    if eff_tier == "bronze" and et.bronze_ttl is not None:
                        eff_valid_to = _iso_utc(now_dt + et.bronze_ttl)
                    elif eff_tier == "silver" and et.silver_ttl is not None:
                        eff_valid_to = _iso_utc(now_dt + et.silver_ttl)
                eff_grounding = encode_grounding(change.grounding)

                eff_scope = validate_scope(change.scope) if change.scope is not None else None
                base_write = self._set(self.ontology, change.type, properties)
                if isinstance(change, Patch) and base_write.ref.id != change.id:
                    raise SchemaViolationError(f"the identity of {change.type} '{change.id}' does not change")
                write = SetEntity(
                    ref=base_write.ref,
                    cells=base_write.cells,
                    texts=base_write.texts,
                    scope=eff_scope,
                    tier=eff_tier,
                    valid_to=eff_valid_to,
                    authored_by=change.authored_by,
                    grounding=eff_grounding,
                )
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

    async def put(self, type: str, properties: Mapping[str, JsonValue], *, scope: str | None = None) -> Entity:
        """Create an entity of *type*, or replace all properties of the existing entity with the same identity."""
        await self.apply([Put(type=type, properties=dict(properties), scope=scope)])
        return await self.get(type, str(properties[self.ontology.entity_type(type).identity.name]))

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue], *, scope: str | None = None) -> Entity:
        """Update selected properties on an existing entity; ``None`` values unset those properties."""
        await self.apply([Patch(type=type, id=id, properties=dict(properties), scope=scope)])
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

    # -- bi-temporal & medallion operations --------------------------------------------

    async def history(self, type: str, id: str) -> list[EntityVersion]:
        """Return all recorded bi-temporal versions of ``(type, id)`` oldest-first."""
        self.ontology.entity_type(type)
        return await asyncio.to_thread(self.store.history, Ref(type=type, id=id))

    async def at(self, type: str, id: str, *, valid_at: str | None = None, recorded_at: str | None = None) -> EntityVersion:
        """Return the version of ``(type, id)`` effective at ``(valid_at, recorded_at)``.

        Raises:
            SchemaViolationError: If *type* is not in the ontology.
            NotFoundError: If no version matches the requested bi-temporal point.
        """
        self.ontology.entity_type(type)
        found = await asyncio.to_thread(
            lambda: self.store.version_at(Ref(type=type, id=id), valid_at=valid_at, recorded_at=recorded_at)
        )
        if found is None or found.op == "delete":
            raise NotFoundError(f"there is no {type} '{id}' at the requested time")
        return found

    async def find_versions(
        self,
        type: str,
        *,
        tier: AuthorityTier | None = None,
        min_tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        valid_at: str | None = None,
        recorded_at: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EntityVersion]:
        """Query bi-temporal versions of *type* filtered by medallion tier, status, scope, and time."""
        self.ontology.entity_type(type)
        norm_scopes = self._normalize_scopes(scopes)
        return await asyncio.to_thread(
            lambda: self.store.versions(
                type,
                tier=tier,
                min_tier=min_tier,
                status=status,
                scopes=norm_scopes,
                valid_at=valid_at,
                recorded_at=recorded_at,
                limit=limit,
                offset=offset,
            )
        )

    async def history_since(
        self,
        after_seq: int = 0,
        *,
        types: Sequence[str] | None = None,
        tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 100,
    ) -> list[EntityVersion]:
        """Return ``entity_versions`` rows with ``seq > after_seq`` ordered ascending by ``seq``."""
        if types is not None:
            for label in types:
                self.ontology.entity_type(label)
        norm_scopes = self._normalize_scopes(scopes)
        return await asyncio.to_thread(
            lambda: self.store.history_since(
                after_seq,
                types=types,
                tier=tier,
                status=status,
                scopes=norm_scopes,
                limit=limit,
            )
        )

    async def promote(
        self,
        type: str,
        id: str,
        *,
        tier: AuthorityTier,
        actor: str,
        grounding: Grounding | str | None = None,
        valid_to: str | None = None,
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        allow_gold: bool = False,
    ) -> EntityVersion:
        """Promote an active entity to ``silver`` or ``gold`` with structural gates.

        Domain ``attributes`` are never mutated; medallion tier, TTL, and
        grounding live exclusively in ``entity_versions``.

        - Promoting to ``silver`` requires non-empty empirical ``grounding`` (string or structured ``Grounding``).
        - Promoting to ``gold`` requires ``allow_gold=True`` (guarded by ``knowledge.gold:write`` in ``GatedKnowledge``).
        """
        et = self.ontology.entity_type(type)
        ref = Ref(type=type, id=id)

        def _do_promote() -> EntityVersion:
            current_props = self.store.entity(ref)
            if current_props is None:
                raise NotFoundError(f"there is no {type} '{id}'")
            latest = self.store.version_at(ref)
            if latest is not None and latest.status in ("revoked", "superseded"):
                raise AuthorityError(f"cannot promote {type} '{id}' with status '{latest.status}'")
            if tier == "gold" and not allow_gold:
                raise AuthorityError("promoting to gold requires gold authority (knowledge.gold:write)")

            if isinstance(grounding, Grounding):
                eff_summary: str | None = grounding.summary.strip() or None
                encoded_grounding: str | None = encode_grounding(grounding) if eff_summary else None
            elif isinstance(grounding, str):
                eff_summary = grounding.strip() or None
                encoded_grounding = eff_summary
            else:
                if latest is not None and latest.grounding_detail is not None:
                    eff_summary = latest.grounding_detail.summary.strip() or None
                    encoded_grounding = encode_grounding(latest.grounding_detail)
                else:
                    eff_summary = (latest.grounding if latest else None)
                    eff_summary = eff_summary.strip() or None if isinstance(eff_summary, str) else None
                    encoded_grounding = eff_summary

            if tier == "silver" and not eff_summary:
                raise AuthorityError("promoting to silver requires empirical grounding (commit, test, pass, or eval reference)")

            now_dt = datetime.now(timezone.utc)
            now_iso = _iso_utc(now_dt)
            vfrom = (latest.valid_from if latest is not None else None) or now_iso
            clear_vto = False
            eff_vto: str | None = valid_to
            if tier == "gold":
                clear_vto = True
                eff_vto = None
            elif tier == "silver" and eff_vto is None:
                eff_ttl = et.silver_ttl if (ttl == DEFAULT_SILVER_TTL and et.silver_ttl is not None) else ttl
                if eff_ttl is not None:
                    eff_vto = _iso_utc(now_dt + eff_ttl)

            base_write = self._set(self.ontology, type, current_props)
            write = SetEntity(
                ref=base_write.ref,
                cells=base_write.cells,
                texts=base_write.texts,
                op="promote",
                tier=tier,
                status="active",
                valid_from=vfrom,
                valid_to=eff_vto,
                clear_valid_to=clear_vto,
                authored_by=actor,
                grounding=encoded_grounding,
                recorded_at=now_iso,
            )
            self.store.apply([write])
            updated = self.store.version_at(ref)
            assert updated is not None
            return updated

        return await asyncio.to_thread(_do_promote)

    async def revoke(
        self,
        type: str,
        id: str,
        *,
        actor: str,
        reason: str | None = None,
        superseded_by: str | None = None,
        valid_to: str | None = None,
    ) -> EntityVersion:
        """Immediately revoke or supersede an entity in valid time while preserving version history."""
        self.ontology.entity_type(type)
        ref = Ref(type=type, id=id)

        def _do_revoke() -> EntityVersion:
            current_props = self.store.entity(ref)
            if current_props is None:
                raise NotFoundError(f"there is no {type} '{id}'")
            latest = self.store.version_at(ref)
            now_iso = _iso_utc()
            eff_vto = valid_to or now_iso
            new_status: RecordStatus = "superseded" if superseded_by else "revoked"
            prev_detail = latest.grounding_detail if latest is not None else None
            prev_summary = latest.grounding if latest is not None else None
            if reason and reason.strip():
                note = f"retracted: {reason.strip()}"
                eff_summary: str | None = f"{prev_summary}; {note}" if prev_summary else note
                if prev_detail is not None:
                    updated_detail = prev_detail.model_copy(
                        update={
                            "summary": eff_summary,
                            "metadata": {**prev_detail.metadata, "retracted_reason": reason.strip()},
                        }
                    )
                    eff_grounding = encode_grounding(updated_detail)
                else:
                    eff_grounding = eff_summary
            else:
                eff_grounding = encode_grounding(prev_detail) if prev_detail is not None else prev_summary
            tier: AuthorityTier = latest.tier if latest is not None else "bronze"
            vfrom = (latest.valid_from if latest is not None else None) or now_iso

            base_write = self._set(self.ontology, type, current_props)
            writes: list[Write] = [
                SetEntity(
                    ref=base_write.ref,
                    cells=base_write.cells,
                    texts=base_write.texts,
                    op="revoke",
                    tier=tier,
                    status=new_status,
                    valid_from=vfrom,
                    valid_to=eff_vto,
                    authored_by=actor,
                    grounding=eff_grounding,
                    recorded_at=now_iso,
                )
            ]
            if superseded_by:
                for rel in ("supersedes", f"supersedes_{type.lower()}"):
                    if self.ontology.joins(type, rel, type):
                        if self.store.entity(Ref(type=type, id=superseded_by)) is None:
                            raise NotFoundError(f"there is no {type} '{superseded_by}'")
                        writes.append(AddLink(Link(source=Ref(type=type, id=superseded_by), type=rel, target=ref)))
                        break
            self.store.apply(writes)
            updated = self.store.version_at(ref)
            assert updated is not None
            return updated

        return await asyncio.to_thread(_do_revoke)
