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
from typing import Protocol

from pydantic import JsonValue

from tinderbox.knowledge.model import Link, Ref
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
    """

    ref: Ref
    cells: Mapping[str, Cell]
    texts: Mapping[str, str]


@dataclass(frozen=True)
class DropEntity:
    """Write operation that deletes an entity along with all incoming and outgoing links."""

    ref: Ref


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

    def entities(self, selection: Selection) -> list[tuple[Ref, dict[str, JsonValue]]]:
        """Return entities matching *selection* in the selection's requested order."""
        ...

    def links(self, source: Ref | None, type: str | None, target: Ref | None) -> list[Link]:
        """Return links matching all non-``None`` filters among *source*, *type*, and *target*."""
        ...

    def candidates(self, trigrams: Sequence[str], type: str | None, limit: int) -> list[Candidate]:
        """Return up to *limit* candidate texts containing at least one trigram in *trigrams*.

        If *type* is not ``None``, restricts results to entities of that type.
        """
        ...

    def close(self) -> None:
        """Close underlying store resources."""
        ...
