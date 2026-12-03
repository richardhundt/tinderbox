"""The port of a store: what a knowledge base asks of the database under
it.

A store keeps three things: entities, the cells of their properties, and
links.  It has no table for an entity type.  What a value is and how it
compares is settled before a store sees it: a write comes with each cell,
and a read with a selection.

It also keeps the ontology that its entities were written under, as a
document that it does not read.  So a store cannot be opened under
another ontology than its own.

And it keeps marks: a JSON document under a name, written in the same
step as a batch of writes.  A store does not read a mark.  Whoever writes
facts from somewhere else keeps there how far it has come, so that the
facts and the place are never apart.

A store is not a coroutine; a knowledge base gives it a thread.  One store
has one database of its own, which no other piece opens.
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
    """Make the entity, or replace each of its cells.  ``texts`` has, for
    each property that a search reads, its text as the search folds it."""

    ref: Ref
    cells: Mapping[str, Cell]
    texts: Mapping[str, str]


@dataclass(frozen=True)
class DropEntity:
    """Remove the entity, and each link from it and to it."""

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
    """A text that has one of the trigrams of a search: whose it is, and
    the text."""

    ref: Ref
    name: str
    text: str


class Store(Protocol):
    """What every store does.  ``tests/knowledge/store_rules.py`` has the
    rules that each implementation is held to."""

    def ontology(self) -> JsonValue | None:
        """The ontology that the store keeps, as it was given, or ``None``
        for a store that was given none."""
        ...

    def set_ontology(self, document: JsonValue, writes: Sequence[Write] = ()) -> None:
        """Keep *document* as the ontology and make each of *writes*: both,
        or neither."""
        ...

    def apply(self, writes: Sequence[Write], mark: tuple[str, JsonValue] | None = None) -> None:
        """Make each of *writes*, in order, and keep the document of
        *mark* under its name: all of it, or none."""
        ...

    def mark(self, name: str) -> JsonValue | None:
        """The document that was last kept under *name*, or ``None``."""
        ...

    def refs(self) -> list[Ref]:
        """Each entity that there is, by its type and its id."""
        ...

    def entity(self, ref: Ref) -> dict[str, JsonValue] | None:
        """The value of each property of the entity, or ``None`` when
        there is no such entity."""
        ...

    def entities(self, selection: Selection) -> list[tuple[Ref, dict[str, JsonValue]]]:
        """The entities that *selection* asks for, in its order."""
        ...

    def links(self, source: Ref | None, type: str | None, target: Ref | None) -> list[Link]:
        """The links that have each of what is given, by source, type and
        target."""
        ...

    def candidates(self, trigrams: Sequence[str], type: str | None, limit: int) -> list[Candidate]:
        """Texts that have one or more of *trigrams*, of entities of
        *type* when it is given; *limit* at most."""
        ...

    def close(self) -> None: ...
