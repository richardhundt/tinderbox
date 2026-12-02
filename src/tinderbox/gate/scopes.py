"""Scopes: what a caller may do, each written ``noun:verb``.

    Order:read      Return:write      *:read      Order:*

The noun is a type of the ontology, and the verb is ``read`` or ``write``.
``*`` stands for every noun, or for both verbs.  A set of scopes allows
what one of them allows, and nothing else: there is no scope that takes
away.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

READ = "read"
WRITE = "write"
VERBS = (READ, WRITE)
"""What can be done to a noun."""

ANY = "*"
"""Every noun, or both verbs."""


class NotAScope(ValueError):
    """The text is not a scope: ``noun:verb``, with a verb that there is."""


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
        """The scope that *text* writes: ``Order:read``."""
        noun, colon, verb = text.partition(":")
        if colon == "":
            raise NotAScope(f"'{text}' is not a scope: a scope is noun:verb")
        return cls(noun, verb)

    def allows(self, verb: str, noun: str) -> bool:
        return self.noun in (ANY, noun) and self.verb in (ANY, verb)

    def __str__(self) -> str:
        return f"{self.noun}:{self.verb}"


class Scopes:
    """A set of scopes.  With none, nothing is allowed."""

    def __init__(self, scopes: Iterable[str | Scope] = ()) -> None:
        self._scopes = frozenset(one if isinstance(one, Scope) else Scope.parse(one) for one in scopes)

    def allows(self, verb: str, noun: str) -> bool:
        """Whether one of the scopes lets *verb* be done to *noun*.  To
        write is not to read: each is allowed by a scope of its own."""
        if verb not in VERBS:
            raise ValueError(f"'{verb}' is not a verb: {', '.join(VERBS)}")
        return any(one.allows(verb, noun) for one in self._scopes)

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
