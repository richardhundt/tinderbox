"""The gate: the scopes of each role.

A role here is a role of a protocol, named with the name of its protocol:
``Refund/support`` (Richard, 2026-12-02: "Why can't they just mean the
same thing?").  The gate loads protocols and keeps their roles and the
grants in its store.  It does not know a principal: an outer layer decides
who plays a role before the gate is involved.  The gate does not know what
its scopes guard either: whoever creates the gate passes it the nouns that
a scope can name.

A noun is either an entity type, ``Order``, or an owned noun, with its
owner's name before a dot: ``runtime.parked``, ``knowledge.ontology``.  An
owner tells the gate which nouns it has (``own``).  The gate does not
check the nouns of an owner that has not told it.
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
"""The name of the grants file in a gate's directory."""


class UnknownRole(LookupError):
    """Raised when no protocol that the gate has loaded has this role."""


class UnknownNoun(ValueError):
    """Raised when the noun of the scope is not one that the gate was
    given."""


class Gate:
    """The roles of the protocols that the gate has loaded, and the scopes
    granted to each role.

    ``nouns`` are the entity types that a scope can name.  It is a plain
    attribute: whoever created the gate sets it again when the types
    change.  ``owned`` maps each owner's name to the nouns that it owns
    (see ``own``).  Each check is a method, ``check`` and ``scope``, so a
    subclass can override what counts as a role or a scope.
    """

    def __init__(self, store: GrantStore, *, nouns: Iterable[str] = (), closing: Callable[[], None] | None = None) -> None:
        self.store = store
        self.nouns = frozenset(nouns)
        self.owned: dict[str, frozenset[str]] = {}
        self._closing = closing

    # -- a gate in a directory ---------------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path) -> Self:
        """Create a gate, with a store for the grants, in *directory*.
        The method creates *directory* when it does not exist, and
        otherwise the directory must be empty.  Use it for a deployment
        that does not have a knowledge service: the directory of such a
        deployment has a gate of its own."""
        where = Path(directory)
        where.mkdir(parents=True, exist_ok=True)
        if any(where.iterdir()):
            raise FileExistsError(f"{where} is not empty")
        SqliteGrantStore.create(where / GRANTS).close()
        return cls.open(where)

    @classmethod
    def open(cls, directory: str | Path) -> Self:
        """Open the gate in *directory*, which ``create`` created."""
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
        """A context manager.  Register the nouns ``owner.name``, for each
        of *names*, as the nouns of *owner* until the block exits.  Inside
        the block, a scope on another noun of that owner raises
        ``UnknownNoun``.  Calling ``own`` again with the same names is not
        an error.  Calling it with other names for an owner that has nouns
        raises ``ValueError``."""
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
        """Keep the roles of *protocol*.  The gate knows a protocol by its
        name, so two versions of a protocol share a role's grants, and the
        roles under a name are the roles of every version that was
        loaded."""
        if not isinstance(protocol, Protocol):
            raise ValueError(f"a gate loads a protocol, not {protocol!r}")
        await asyncio.to_thread(self.store.learn, protocol.name, sorted(declared.name for declared in protocol.roles))

    async def forget(self, protocol: str) -> None:
        """Forget the roles of the protocol named *protocol*.  Their
        grants stay in the store and become stale."""
        await asyncio.to_thread(self.store.forget, protocol)

    async def roles(self) -> list[str]:
        """Return each role of the loaded protocols, as
        ``Protocol/role``."""
        return [f"{protocol}/{role}" for protocol, role in await asyncio.to_thread(self.store.roles)]

    async def role(self, name: str) -> str:
        """Return *name* when it can hold grants; see ``check``."""
        return self.check(name, await self._known())

    async def _known(self) -> dict[str, set[str]]:
        known: dict[str, set[str]] = {}
        for protocol, role in await asyncio.to_thread(self.store.roles):
            known.setdefault(protocol, set()).add(role)
        return known

    def check(self, name: str, known: Mapping[str, Set[str]]) -> str:
        """Return *name* when it can hold grants, and raise
        ``UnknownRole`` otherwise.  ``Protocol/role`` must be a role of a
        protocol in *known*.  A name without a ``/`` is outside any
        protocol, and the gate does not check it: the name means whatever
        the deployment says it means."""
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
        """Return the scope when its noun is ``*`` (any noun), one of the
        gate's entity types, or one of its owner's nouns.  The gate does not check
        a noun of an owner that has not told the gate its nouns: such a
        noun means whatever its owner says it means."""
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
        """Give *role* a scope.  Granting the same scope again does not
        add a second grant."""
        role, scope = await self.role(role), self.scope(scope)
        await asyncio.to_thread(self.store.grant, role, str(scope))

    async def revoke(self, role: str, scope: str | Scope) -> None:
        """Take a scope from *role*.  The gate checks neither the role nor
        the scope, so a grant that has gone stale can be removed.  Revoking
        a grant that does not exist is not an error."""
        await asyncio.to_thread(self.store.revoke, role, str(scope))

    async def scopes(self, role: str) -> Scopes:
        """Return the scopes of *role*, which are empty when nothing was
        granted to it."""
        return Scopes(await asyncio.to_thread(self.store.scopes, await self.role(role)))

    async def held(self, role: str) -> Scopes:
        """Return what *role* holds now: its scopes, or no scopes for a
        role that the gate does not have.  Use this method in code that
        asks what a principal may do, and that is not the place to decide
        whether the role exists."""
        try:
            return await self.scopes(role)
        except UnknownRole:
            return Scopes()

    async def grants(self) -> dict[str, Scopes]:
        """Return each role that has a grant, with its scopes."""
        found: dict[str, list[str]] = {}
        for role, scope in await asyncio.to_thread(self.store.grants):
            found.setdefault(role, []).append(scope)
        return {role: Scopes(scopes) for role, scopes in found.items()}

    async def stale(self) -> list[tuple[str, str]]:
        """Return the grants that the protocols and the nouns no longer
        support: a grant to a role that no loaded protocol has, or on a
        noun that does not exist.  The result is a report only: the gate
        does not refuse anything because of it, and such a grant does not
        allow anything that exists."""
        known = await self._known()
        found = []
        for role, scope in await asyncio.to_thread(self.store.grants):
            try:
                self.check(role, known)
                self.scope(scope)
            except (UnknownRole, ValueError):  # a noun that is none and a text that is no scope are ValueErrors
                found.append((role, scope))
        return found
