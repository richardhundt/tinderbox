"""The port of a store: the calls that a knowledge base makes on the
database under it.

A store keeps three things: entities, the cells of their properties, and
links.  It does not have a table for each entity type.  The knowledge base
settles each value's normal form and how it compares before the store sees
the value.  So each write carries its cells, and each read carries a
selection.

A store also keeps the ontology that its entities were written under, as a
document that it does not read.  So a knowledge base cannot open a store
under an ontology other than the store's own.

A store also keeps marks.  A mark is a JSON document under a name, written
in the same transaction as a batch of writes, and the store does not read
it.  A writer that copies facts from another source keeps in a mark how
far it has read in that source, so that the facts and that position are
always written together.

A store's methods are not coroutines; the knowledge base calls each one in
a thread.  Each store has its own database, and no other piece opens that
database.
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
    """A write that creates the entity, or replaces all of its cells.
    ``texts`` maps each property that a search reads to the property's
    text, folded as the search folds it."""

    ref: Ref
    cells: Mapping[str, Cell]
    texts: Mapping[str, str]


@dataclass(frozen=True)
class DropEntity:
    """A write that removes the entity, and each link from it and to
    it."""

    ref: Ref


@dataclass(frozen=True)
class AddLink:
    link: Link


@dataclass(frozen=True)
class DropLink:
    link: Link


Write = SetEntity | DropEntity | AddLink | DropLink


@dataclass(frozen=True)
class Candidate:
    """A text that has at least one of a search's trigrams: the entity
    and the property that the text belongs to, and the text."""

    ref: Ref
    name: str
    text: str


class Store(Protocol):
    """The methods that every store implements.
    ``tests/knowledge/store_rules.py`` has the rules that each
    implementation must pass."""

    def ontology(self) -> JsonValue | None:
        """Return the ontology that the store keeps, unchanged from how it
        was set, or ``None`` when no ontology has been set."""
        ...

    def set_ontology(self, document: JsonValue, writes: Sequence[Write] = ()) -> None:
        """Keep *document* as the ontology and apply each of *writes*, in
        one transaction: both happen, or neither does."""
        ...

    def apply(self, writes: Sequence[Write], mark: tuple[str, JsonValue] | None = None) -> None:
        """Apply each of *writes* in order, and keep the document of *mark*
        under its name, in one transaction: all of it happens, or none of
        it does."""
        ...

    def mark(self, name: str) -> JsonValue | None:
        """Return the document that was last kept under *name*, or
        ``None``."""
        ...

    def refs(self) -> list[Ref]:
        """Return the ref of each entity in the store."""
        ...

    def entity(self, ref: Ref) -> dict[str, JsonValue] | None:
        """Return the value of each property of the entity, or ``None``
        when the entity does not exist."""
        ...

    def entities(self, selection: Selection) -> list[tuple[Ref, dict[str, JsonValue]]]:
        """Return the entities that *selection* selects, in the
        selection's order."""
        ...

    def links(self, source: Ref | None, type: str | None, target: Ref | None) -> list[Link]:
        """Return the links that match each of *source*, *type* and
        *target* that is not ``None``."""
        ...

    def candidates(self, trigrams: Sequence[str], type: str | None, limit: int) -> list[Candidate]:
        """Return at most *limit* texts that have one or more of
        *trigrams*.  When *type* is given, return only the texts of
        entities of that type."""
        ...

    def close(self) -> None: ...
