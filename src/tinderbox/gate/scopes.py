"""Scopes: what a caller may do, each written ``noun:verb``.

    Order:read      Return:write      *:read      Order:*

The noun is a type of the ontology, and the verb is ``read`` or ``write``.
``*`` stands for every noun, or for both verbs.  A set of scopes allows
exactly what at least one of its scopes allows.  There is no scope that
takes a permission away.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

READ = "read"
WRITE = "write"
VERBS = (READ, WRITE)
"""The verbs: what a caller can do to a noun."""

ANY = "*"
"""Every noun, or both verbs."""


class NotAScope(ValueError):
    """Raised when the text is not a scope: ``noun:verb``, with a known
    verb."""


OWN = "."
"""The separator in a noun that is not an entity type.  Such a noun is
its owner's name, a dot, and the noun's name within that owner, as
``runtime.parked`` and ``gate.grants``.  The label of an entity type does
not have a dot, so the two kinds of noun never collide."""


class Refused(PermissionError):
    """Raised when the scopes do not allow the verb on the noun."""

    def __init__(self, verb: str, noun: str) -> None:
        super().__init__(f"no scope lets a caller {verb} {noun}: it takes {noun}:{verb}")
        self.verb = verb
        self.noun = noun


@dataclass(frozen=True, order=True)
class Scope:
    """One scope: a noun and a verb, either of which can be ``*``."""

    noun: str
    verb: str

    def __post_init__(self) -> None:
        if self.noun == "" or self.noun != self.noun.strip() or ":" in self.noun:
            raise NotAScope(f"'{self.noun}' is not the noun of a scope")
        if self.verb not in (*VERBS, ANY):
            raise NotAScope(f"'{self.verb}' is not a verb of a scope: {', '.join(VERBS)} or {ANY}")

    @classmethod
    def parse(cls, text: str) -> Scope:
        """Parse *text*, such as ``Order:read``, into a scope."""
        noun, colon, verb = text.partition(":")
        if colon == "":
            raise NotAScope(f"'{text}' is not a scope: a scope is noun:verb")
        return cls(noun, verb)

    def allows(self, verb: str, noun: str) -> bool:
        """Return whether this scope allows *verb* on *noun*.  A ``*`` for
        the noun means every entity type.  A noun with a dot belongs to an
        owner (``runtime.parked``), and only a scope that names that noun
        allows it.  Otherwise a caller who may read every type could read
        everything else as well."""
        named = self.noun == noun or (self.noun == ANY and OWN not in noun)
        return named and self.verb in (ANY, verb)

    def __str__(self) -> str:
        return f"{self.noun}:{self.verb}"


class Scopes:
    """A set of scopes.  An empty set does not allow anything."""

    def __init__(self, scopes: Iterable[str | Scope] = ()) -> None:
        self._scopes = frozenset(one if isinstance(one, Scope) else Scope.parse(one) for one in scopes)

    def allows(self, verb: str, noun: str) -> bool:
        """Return whether one of the scopes allows *verb* on *noun*.
        Writing does not imply reading: each verb needs a scope of its
        own."""
        if verb not in VERBS:
            raise ValueError(f"'{verb}' is not a verb: {', '.join(VERBS)}")
        return any(one.allows(verb, noun) for one in self._scopes)

    def need(self, verb: str, noun: str) -> None:
        """Raise ``Refused`` unless one of the scopes allows *verb* on
        *noun*."""
        if not self.allows(verb, noun):
            raise Refused(verb, noun)

    def __iter__(self) -> Iterator[Scope]:
        return iter(sorted(self._scopes))

    def __len__(self) -> int:
        return len(self._scopes)

    def __contains__(self, scope: object) -> bool:
        return (Scope.parse(scope) if isinstance(scope, str) else scope) in self._scopes

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Scopes) and other._scopes == self._scopes

    def __hash__(self) -> int:
        return hash(self._scopes)

    def __repr__(self) -> str:
        return f"Scopes({[str(one) for one in self]})"
