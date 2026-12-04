"""The gate: the scopes of each role.

A role here is a role of a protocol, by the name of its protocol:
``Refund/support`` (Richard, 2026-12-02: "Why can't they just mean the
same thing?").  The gate loads protocols and keeps their roles and the
grants in its store.  It knows no principal: who plays a role is asked and
answered before the gate.  It knows nothing of what its scopes guard
either: the nouns that a scope can name are handed to it.

A noun is an entity type, ``Order``, or somebody's own, with the name of
whose it is before a dot: ``runtime.parked``, ``knowledge.ontology``.
Whoever owns such nouns tells the gate which there are (``own``); the
nouns of an owner that the gate was not told of are not checked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Self

from flint.model.protocol import Protocol

from tinderbox.gate.scopes import ANY, OWN, Scope, Scopes
from tinderbox.gate.sqlite import SqliteGrantStore
from tinderbox.gate.store import GrantStore

GRANTS = "grants.sqlite"
"""The file of the grants in a directory."""


class UnknownRole(LookupError):
    """No protocol that the gate has loaded has this role."""


class UnknownNoun(ValueError):
    """The noun of the scope is not one that the gate was given."""


class Gate:
    """The roles of the protocols that were loaded, and the scopes granted
    to each.

    ``nouns`` are the entity types that a scope can name.  It is a plain
    member: whoever made the gate sets it again when the types change.
    ``owned`` are the nouns that are somebody's own, by the name of whose
    they are (``own``).  Each check is a method, so a subclass can change
    what a role or a scope is: ``check`` and ``scope``.
    """

    def __init__(self, store: GrantStore, *, nouns: Iterable[str] = (), closing: Callable[[], None] | None = None) -> None:
        self.store = store
        self.nouns = frozenset(nouns)
        self.owned: dict[str, frozenset[str]] = {}
        self._closing = closing

    # -- a gate in a directory ---------------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path) -> Self:
        """A new gate in *directory*, which is made, or is empty: a store
        for the grants.  It is for a deployment with no knowledge service,
        whose directory has a gate of its own."""
        where = Path(directory)
        where.mkdir(parents=True, exist_ok=True)
        if any(where.iterdir()):
            raise FileExistsError(f"{where} is not empty")
        SqliteGrantStore.create(where / GRANTS).close()
        return cls.open(where)

    @classmethod
    def open(cls, directory: str | Path) -> Self:
        """The gate in *directory*, which ``create`` made."""
        store = SqliteGrantStore.open(Path(directory) / GRANTS)
        return cls(store, closing=store.close)

    def close(self) -> None:
        """Close the store, when this gate opened it."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- the nouns that are somebody's own ---------------------------------------------

    @contextmanager
    def own(self, owner: str, names: Iterable[str]) -> Iterator[None]:
        """Have the nouns ``owner.name`` for each of *names* be the ones
        that *owner* has, until the block is left: a scope on another
        noun of that owner is then ``UnknownNoun``.  The same names again
        are no error; other names for an owner that has some are."""
        given = frozenset(names)
        if OWN in owner or owner == "" or any(OWN in name or name == "" for name in given):
            raise ValueError(f"'{owner}' with {sorted(given)} does not name nouns: an owner and a name have no dot")
        if owner in self.owned:
            if self.owned[owner] != given:
                raise ValueError(f"'{owner}' has the nouns {', '.join(sorted(self.owned[owner]))} already")
            yield
            return
        self.owned[owner] = given
        try:
            yield
        finally:
            self.owned.pop(owner, None)

    # -- roles -------------------------------------------------------------------------

    async def load(self, protocol: Protocol) -> None:
        """Keep the roles of *protocol*.  A protocol is known here by its
        name, so two versions of one share the grants of a role, and the
        roles of a name are those of each version that was loaded."""
        if not isinstance(protocol, Protocol):
            raise ValueError(f"a gate loads a protocol, not {protocol!r}")
        await asyncio.to_thread(self.store.learn, protocol.name, sorted(declared.name for declared in protocol.roles))

    async def forget(self, protocol: str) -> None:
        """Forget the roles of the protocol named *protocol*.  Their
        grants stay in the store and are stale."""
        await asyncio.to_thread(self.store.forget, protocol)

    async def roles(self) -> list[str]:
        """Each role of the protocols that were loaded, as
        ``Protocol/role``."""
        return [f"{protocol}/{role}" for protocol, role in await asyncio.to_thread(self.store.roles)]

    async def role(self, name: str) -> str:
        """*name*, when it can hold grants; see ``check``."""
        return self.check(name, await self._known())

    async def _known(self) -> dict[str, set[str]]:
        known: dict[str, set[str]] = {}
        for protocol, role in await asyncio.to_thread(self.store.roles):
            known.setdefault(protocol, set()).add(role)
        return known

    def check(self, name: str, known: Mapping[str, Set[str]]) -> str:
        """*name*, when it can hold grants.  ``Protocol/role`` is a role of
        a protocol that is among *known*.  A name with no ``/`` is outside
        any protocol and is not checked: it is whatever the deployment
        says it is."""
        if name == "" or name != name.strip():
            raise ValueError(f"'{name}' is not the name of a role")
        protocol, slash, role = name.partition("/")
        if slash == "":
            return name
        if protocol not in known:
            raise UnknownRole(f"no protocol '{protocol}' is loaded, so there is no role '{name}'")
        if role not in known[protocol]:
            raise UnknownRole(f"'{role}' is not a role of protocol '{protocol}': {', '.join(sorted(known[protocol]))}")
        return name

    def scope(self, text: str | Scope) -> Scope:
        """The scope, when its noun is ``*``, an entity type of the
        gate's, or one of its owner's own.  A noun of an owner that the
        gate was not told of is not checked: it is whatever its owner
        says it is."""
        scope = text if isinstance(text, Scope) else Scope.parse(text)
        if scope.noun == ANY:
            return scope
        owner, dot, name = scope.noun.partition(OWN)
        if dot == "":
            if scope.noun not in self.nouns:
                raise UnknownNoun(f"'{scope.noun}' of '{scope}' is not a noun here: {', '.join(sorted(self.nouns))}")
        elif owner in self.owned and name not in self.owned[owner]:
            raise UnknownNoun(f"'{scope.noun}' of '{scope}' is not a noun of '{owner}': it has {', '.join(sorted(self.owned[owner]))}")
        return scope

    # -- grants ------------------------------------------------------------------------

    async def grant(self, role: str, scope: str | Scope) -> None:
        """Give *role* a scope.  The same again is one grant."""
        role, scope = await self.role(role), self.scope(scope)
        await asyncio.to_thread(self.store.grant, role, str(scope))

    async def revoke(self, role: str, scope: str | Scope) -> None:
        """Take a scope from *role*.  Neither is checked, so a grant that
        has gone stale can be removed; one that is not there is no error."""
        await asyncio.to_thread(self.store.revoke, role, str(scope))

    async def scopes(self, role: str) -> Scopes:
        """The scopes of *role*: none, when nothing was granted to it."""
        return Scopes(await asyncio.to_thread(self.store.scopes, await self.role(role)))

    async def held(self, role: str) -> Scopes:
        """What *role* holds now: its scopes, and none for a role that the
        gate does not have.  For whoever asks what a caller may do and is
        not the one to say whether there is such a role."""
        try:
            return await self.scopes(role)
        except UnknownRole:
            return Scopes()

    async def grants(self) -> dict[str, Scopes]:
        """Each role that has a grant, with its scopes."""
        found: dict[str, list[str]] = {}
        for role, scope in await asyncio.to_thread(self.store.grants):
            found.setdefault(role, []).append(scope)
        return {role: Scopes(scopes) for role, scopes in found.items()}

    async def stale(self) -> list[tuple[str, str]]:
        """The grants that the protocols and the nouns no longer bear: a
        role that no loaded protocol has, or a noun that is none.  It is a
        finding: nothing is refused for it, and such a grant lets nothing
        be done that there is."""
        known = await self._known()
        found = []
        for role, scope in await asyncio.to_thread(self.store.grants):
            try:
                self.check(role, known)
                self.scope(scope)
            except (UnknownRole, ValueError):  # a noun that is none and a text that is no scope are ValueErrors
                found.append((role, scope))
        return found
