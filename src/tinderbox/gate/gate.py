"""The gate: the scopes of each role.

A role here is a role of a protocol, by the name of its protocol:
``Refund/support`` (Richard, 2026-12-02: "Why can't they just mean the
same thing?").  The gate is given the protocols in force and the nouns
that a scope can name, and it keeps the grants in its store.  It knows no
principal: who plays a role is asked and answered before the gate.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from flint.model.protocol import Protocol

from tinderbox.gate.scopes import ANY, Scope, Scopes
from tinderbox.gate.store import GrantStore


class UnknownRole(LookupError):
    """No protocol that the gate was given has this role."""


class UnknownNoun(ValueError):
    """The noun of the scope is not one that the gate was given."""


class Gate:
    """The roles of some protocols, and the scopes granted to each.

    *nouns* are what a scope can name: the entity types of the ontology
    that the scopes guard.  *protocols* are the ones in force; ``load``
    adds one.  Each check is a method, so a subclass can change what a
    role or a scope is: ``role`` and ``scope``.
    """

    def __init__(self, store: GrantStore, *, nouns: Iterable[str], protocols: Iterable[Protocol] = ()) -> None:
        self.store = store
        self.nouns = frozenset(nouns)
        self._roles: dict[str, set[str]] = {}
        for protocol in protocols:
            self.load(protocol)

    def load(self, protocol: Protocol) -> None:
        """Make the roles of *protocol* known.  A protocol is known here
        by its name, so two versions of one share the grants of a role."""
        if not isinstance(protocol, Protocol):
            raise ValueError(f"a gate loads a protocol, not {protocol!r}")
        self._roles.setdefault(protocol.name, set()).update(declared.name for declared in protocol.roles)

    def roles(self) -> list[str]:
        """Each role of the protocols that are loaded, as ``Protocol/role``."""
        return sorted(f"{protocol}/{role}" for protocol, roles in self._roles.items() for role in roles)

    def role(self, name: str) -> str:
        """*name*, when it can hold grants.  ``Protocol/role`` is a role of
        a protocol that is loaded.  A name with no ``/`` is outside any
        protocol and is not checked: it is whatever the deployment says it
        is."""
        if name == "" or name != name.strip():
            raise ValueError(f"'{name}' is not the name of a role")
        protocol, slash, role = name.partition("/")
        if slash == "":
            return name
        if protocol not in self._roles:
            raise UnknownRole(f"no protocol '{protocol}' is loaded, so there is no role '{name}'")
        if role not in self._roles[protocol]:
            raise UnknownRole(f"'{role}' is not a role of protocol '{protocol}': {', '.join(sorted(self._roles[protocol]))}")
        return name

    def scope(self, text: str | Scope) -> Scope:
        """The scope, when its noun is one of the gate's or ``*``."""
        scope = text if isinstance(text, Scope) else Scope.parse(text)
        if scope.noun != ANY and scope.noun not in self.nouns:
            raise UnknownNoun(f"'{scope.noun}' of '{scope}' is not a noun here: {', '.join(sorted(self.nouns))}")
        return scope

    async def grant(self, role: str, scope: str | Scope) -> None:
        """Give *role* a scope.  The same again is one grant."""
        role, scope = self.role(role), self.scope(scope)
        await asyncio.to_thread(self.store.grant, role, str(scope))

    async def revoke(self, role: str, scope: str | Scope) -> None:
        """Take a scope from *role*.  Neither is checked, so a grant that
        has gone stale can be removed; one that is not there is no error."""
        await asyncio.to_thread(self.store.revoke, role, str(scope))

    async def scopes(self, role: str) -> Scopes:
        """The scopes of *role*: none, when nothing was granted to it."""
        return Scopes(await asyncio.to_thread(self.store.scopes, self.role(role)))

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
        found = []
        for role, scope in await asyncio.to_thread(self.store.grants):
            try:
                self.role(role)
                self.scope(scope)
            except (UnknownRole, ValueError):  # a noun that is none and a text that is no scope are ValueErrors
                found.append((role, scope))
        return found
