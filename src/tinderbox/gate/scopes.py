"""Scope value objects (`noun:verb`) and permission evaluation.

    Order:read      Return:write      *:read      Order:*

A noun is an ontology entity type or a dot-qualified owned noun; a verb is
`read` or `write`. `*` matches all entity-type nouns (never owned nouns) or
both verbs. Scopes are strictly additive—a `Scopes` set permits an action if
any member permits it, with no deny rules.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

READ = "read"
WRITE = "write"
VERBS = (READ, WRITE)
"""Supported scope verbs."""

ANY = "*"
"""Wildcard matching all entity-type nouns or both verbs."""


class InvalidScopeError(ValueError):
    """Raised when a string cannot be parsed as a valid `noun:verb` scope."""


OWN = "."
"""Separator for owned (non-entity-type) nouns, formatted as `owner.name`
(e.g. `runtime.parked`, `gate.grants`). Entity-type labels never contain a dot,
preventing namespace collisions."""


class PermissionDeniedError(PermissionError):
    """Raised when a `Scopes` set does not permit the requested verb on a noun.

    Attributes:
        verb: Denied verb (`read` or `write`).
        noun: Target noun.
    """

    def __init__(self, verb: str, noun: str) -> None:
        super().__init__(f"no scope lets a caller {verb} {noun}: it takes {noun}:{verb}")
        self.verb = verb
        self.noun = noun


@dataclass(frozen=True, order=True)
class Scope:
    """Immutable `noun:verb` permission rule, where either side may be `*`.

    Attributes:
        noun: Target entity type, owned noun (`owner.name`), or `*`.
        verb: Action verb (`read`, `write`), or `*`.
    """

    noun: str
    verb: str

    def __post_init__(self) -> None:
        if self.noun == "" or self.noun != self.noun.strip() or ":" in self.noun:
            raise InvalidScopeError(f"'{self.noun}' is not the noun of a scope")
        if self.verb not in (*VERBS, ANY):
            raise InvalidScopeError(f"'{self.verb}' is not a verb of a scope: {', '.join(VERBS)} or {ANY}")

    @classmethod
    def parse(cls, text: str) -> Scope:
        """Parse a `noun:verb` string (e.g. `Order:read`) into a `Scope`.

        Raises:
            InvalidScopeError: If `text` is malformed or uses an unsupported verb.
        """
        noun, colon, verb = text.partition(":")
        if colon == "":
            raise InvalidScopeError(f"'{text}' is not a scope: a scope is noun:verb")
        return cls(noun, verb)

    def allows(self, verb: str, noun: str) -> bool:
        """Return whether this scope permits `verb` on `noun`.

        A wildcard noun (`*`) matches every entity type, but never matches an
        owned noun containing `.` (e.g. `runtime.parked`). Owned nouns must be
        named explicitly so broad entity grants do not leak subsystem
        privileges.
        """
        named = self.noun == noun or (self.noun == ANY and OWN not in noun)
        return named and self.verb in (ANY, verb)

    def __str__(self) -> str:
        return f"{self.noun}:{self.verb}"


class Scopes:
    """Immutable set of `Scope` rules; an empty set denies everything.

    Args:
        scopes: Iterable of `Scope` instances or `noun:verb` strings to parse.
    """

    def __init__(self, scopes: Iterable[str | Scope] = ()) -> None:
        self._scopes = frozenset(one if isinstance(one, Scope) else Scope.parse(one) for one in scopes)

    def allows(self, verb: str, noun: str) -> bool:
        """Return whether any scope in this set permits `verb` on `noun`.

        Permissions are independent per verb: `write` does not imply `read`.

        Raises:
            ValueError: If `verb` is not in `VERBS`.
        """
        if verb not in VERBS:
            raise ValueError(f"'{verb}' is not a verb: {', '.join(VERBS)}")
        return any(one.allows(verb, noun) for one in self._scopes)

    def require(self, verb: str, noun: str) -> None:
        """Require `verb` on `noun`, raising `PermissionDeniedError` if not permitted."""
        if not self.allows(verb, noun):
            raise PermissionDeniedError(verb, noun)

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
