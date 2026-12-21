"""Persistence port (``Store`` protocol) and write/candidate value objects.

A store persists entities, typed property cells, and links in a fixed layout
without per-type tables. ``KnowledgeBase`` validates and normalizes values before
calling the store, so writes carry pre-computed ``Cell`` values and reads accept
compiled ``Selection`` plans.

A store also persists two opaque JSON payloads:
- The ontology document under which its entities were written, preventing a
  knowledge base from opening a store with a mismatched schema.
- Named marks committed in the same transaction as a batch of writes, allowing
  sync writers (such as the bridge) to record their source cursor atomically with
  the facts they project.

All ``Store`` methods are synchronous; ``KnowledgeBase`` offloads each call to a
worker thread. Each store owns its database exclusively.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import JsonValue

from tinderbox.knowledge.model import AuthorityTier, EntityVersion, Link, RecordStatus, Ref
from tinderbox.knowledge.ontology import Cell
from tinderbox.knowledge.selection import Selection


@dataclass(frozen=True)
class SetEntity:
    """Write operation that creates an entity or replaces all of its stored cells.

    Attributes:
        ref: Target entity reference.
        cells: Normalized property cells keyed by property name.
        texts: Search-folded text for each searchable string property, keyed by
            property name.
        op: Bi-temporal history operation label (``put``, ``promote``, ``revoke``).
        tier: Optional medallion authority tier override for this version.
        status: Optional valid-time status override for this version.
        valid_from: Optional ISO-8601 UTC start of valid time.
        valid_to: Optional ISO-8601 UTC end of valid time.
        clear_valid_to: If ``True``, clears ``valid_to`` to ``None`` (open-ended).
        authored_by: Optional principal or role authoring this version.
        grounding: Optional empirical grounding reference for this version.
        recorded_at: Optional explicit transaction timestamp (ISO-8601 UTC).
    """

    ref: Ref
    cells: Mapping[str, Cell]
    texts: Mapping[str, str]
    scope: str | None = None
    op: Literal["put", "promote", "revoke"] = "put"
    tier: AuthorityTier | None = None
    status: RecordStatus | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    clear_valid_to: bool = False
    authored_by: str | None = None
    grounding: str | None = None
    recorded_at: str | None = None


@dataclass(frozen=True)
class DropEntity:
    """Write operation that deletes an entity along with all incoming and outgoing links."""

    ref: Ref
    authored_by: str | None = None
    recorded_at: str | None = None


@dataclass(frozen=True)
class AddLink:
    """Write operation that inserts a link (idempotent if already present)."""

    link: Link


@dataclass(frozen=True)
class DropLink:
    """Write operation that removes a link (no-op if absent)."""

    link: Link


Write = SetEntity | DropEntity | AddLink | DropLink


@dataclass(frozen=True)
class Candidate:
    """Trigram search candidate containing at least one query trigram.

    Attributes:
        ref: Owning entity reference.
        name: Property name.
        text: Folded text stored for that property.
    """

    ref: Ref
    name: str
    text: str


class Store(Protocol):
    """Persistence backend protocol implemented by all knowledge stores.

    Every implementation must pass the contract suite in
    ``tests/knowledge/store_rules.py``.
    """

    def ontology(self) -> JsonValue | None:
        """Return the persisted ontology document as stored, or ``None`` if unset."""
        ...

    def set_ontology(self, document: JsonValue, writes: Sequence[Write] = ()) -> None:
        """Persist *document* as the ontology and apply *writes* atomically in one transaction."""
        ...

    def apply(self, writes: Sequence[Write], mark: tuple[str, JsonValue] | None = None) -> None:
        """Apply *writes* in order and optionally persist *mark* ``(name, document)`` in one transaction."""
        ...

    def mark(self, name: str) -> JsonValue | None:
        """Return the last JSON document persisted under *name*, or ``None`` if unset."""
        ...

    def refs(self) -> list[Ref]:
        """Return references to all entities in the store."""
        ...

    def entity(self, ref: Ref) -> dict[str, JsonValue] | None:
        """Return the property map of *ref*, or ``None`` if the entity does not exist."""
        ...

    def entity_scope(self, ref: Ref) -> str | None:
        """Return the scope of *ref*, or ``None`` if the entity does not exist."""
        ...

    def list_scopes(self, type: str | None = None) -> list[str]:
        """Return sorted distinct scopes present among stored entities, optionally restricted to *type*."""
        ...

    def entities(self, selection: Selection) -> list[tuple[Ref, dict[str, JsonValue]]]:
        """Return entities matching *selection* in the selection's requested order."""
        ...

    def links(self, source: Ref | None, type: str | None, target: Ref | None) -> list[Link]:
        """Return links matching all non-``None`` filters among *source*, *type*, and *target*."""
        ...

    def reachable(
        self,
        start: Ref,
        types: Sequence[str] | None = None,
        *,
        incoming: bool = False,
        max_depth: int | None = None,
        scopes: Sequence[str] | None = None,
        allowed_types: Sequence[str] | None = None,
    ) -> list[tuple[Ref, int]]:
        """Return ``(ref, depth)`` pairs reachable from *start* across 1 or more links.

        Results are ordered by ``(depth, ref.type, ref.id)`` with each reachable
        entity appearing once at its shortest hop distance (never including *start*).
        Traversal never steps through entities outside *scopes* or *allowed_types*.
        Backends without native recursive queries may delegate directly to
        :func:`bfs_reachable`.
        """
        ...

    def candidates(
        self,
        trigrams: Sequence[str],
        type: str | None,
        limit: int,
        *,
        scopes: Sequence[str] | None = None,
    ) -> list[Candidate]:
        """Return up to *limit* candidate texts containing at least one trigram in *trigrams*.

        If *type* is not ``None``, restricts results to entities of that type.
        If *scopes* is not ``None``, restricts results to entities in those scopes.
        """
        ...

    def history(self, ref: Ref) -> list[EntityVersion]:
        """Return all recorded bi-temporal versions of *ref*, ordered oldest to newest."""
        ...

    def version_at(self, ref: Ref, *, valid_at: str | None = None, recorded_at: str | None = None) -> EntityVersion | None:
        """Return the version of *ref* effective at ``(valid_at, recorded_at)``, or ``None``."""
        ...

    def versions(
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
        """Query bi-temporal entity versions of *type* filtered by medallion tier, scope, and time."""
        ...

    def history_since(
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
        ...

    def close(self) -> None:
        """Close underlying store resources."""
        ...


def bfs_reachable(
    store: Store,
    start: Ref,
    types: Sequence[str] | None = None,
    *,
    incoming: bool = False,
    max_depth: int | None = None,
    scopes: Sequence[str] | None = None,
    allowed_types: Sequence[str] | None = None,
) -> list[tuple[Ref, int]]:
    """Portable breadth-first multi-hop traversal built purely on 1-hop ``Store`` primitives.

    Provided so any ``Store`` implementation (including backends without SQL
    ``WITH RECURSIVE``) can implement :meth:`Store.reachable` in one line while
    preserving exact shortest-path depths, cycle termination, and scope/type
    boundary enforcement.
    """
    if max_depth is not None and max_depth < 1:
        raise ValueError("max_depth must be at least 1")
    rel_set = set(types) if types is not None else None
    if rel_set is not None and not rel_set:
        return []
    scope_set = set(scopes) if scopes is not None else None
    if scope_set is not None and not scope_set:
        return []
    type_set = set(allowed_types) if allowed_types is not None else None
    if type_set is not None and not type_set:
        return []
    if store.entity(start) is None:
        return []

    visited: set[Ref] = {start}
    frontier: list[Ref] = [start]
    results: list[tuple[Ref, int]] = []
    depth = 0
    while frontier and (max_depth is None or depth < max_depth):
        depth += 1
        next_frontier: list[Ref] = []
        for current in frontier:
            edges = (
                store.links(None, None, current)
                if incoming
                else store.links(current, None, None)
            )
            for edge in edges:
                if rel_set is not None and edge.type not in rel_set:
                    continue
                nxt = edge.source if incoming else edge.target
                if nxt in visited:
                    continue
                if type_set is not None and nxt.type not in type_set:
                    continue
                if scope_set is not None:
                    nxt_scope = store.entity_scope(nxt)
                    if nxt_scope is None or nxt_scope not in scope_set:
                        continue
                visited.add(nxt)
                results.append((nxt, depth))
                next_frontier.append(nxt)
        frontier = next_frontier
    results.sort(key=lambda item: (item[1], item[0].type, item[0].id))
    return results
