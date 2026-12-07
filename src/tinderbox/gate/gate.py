"""Core `Gate` implementation for protocol roles, nouns, and scope grants.

Protocol roles are qualified as `Protocol/role`; unqualified names (without `/`)
are deployment-defined roles left unchecked by the gate. `Gate` loads protocols
and persists their roles and grants in a `GrantStore`. It has no knowledge of
principals (an outer layer determines who plays each role) or protected
resources (the caller provides the valid nouns).

A noun is either an entity type (e.g. `Order`) or a dot-qualified owned noun
(e.g. `runtime.parked`, `knowledge.ontology`). Subsystems declare their owned
nouns via `own`; nouns under an unregistered owner prefix are not validated.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Self

from charter.model.protocol import Protocol

from tinderbox.gate.scopes import ANY, OWN, Scope, Scopes
from tinderbox.gate.sqlite import SqliteGrantStore
from tinderbox.gate.store import GrantStore

GRANTS = "grants.sqlite"
"""Default SQLite filename for a directory-backed gate."""


class UnknownRoleError(LookupError):
    """Raised when a `Protocol/role` name does not match any loaded protocol role."""


class UnknownNounError(ValueError):
    """Raised when a scope's noun is not a registered entity type or owned noun."""


class Gate:
    """Registry of loaded protocol roles and their granted scopes.

    Args:
        store: Backing `GrantStore` for roles and grants.
        nouns: Initial entity-type nouns allowed in scopes.
        closing: Optional teardown callback invoked by `close`.

    Attributes:
        store: Backing `GrantStore`.
        nouns: `frozenset` of valid entity-type nouns; reassign when the
            ontology changes.
        owned: Mapping of owner prefix to its registered `frozenset` of noun
            names (managed via `own`).

    Subclass hooks:
        Override `check_role` or `validate_scope` to customize role or scope validation.
    """

    def __init__(self, store: GrantStore, *, nouns: Iterable[str] = (), closing: Callable[[], None] | None = None) -> None:
        self.store = store
        self.nouns = frozenset(nouns)
        self.owned: dict[str, frozenset[str]] = {}
        self._closing = closing

    # -- directory-backed gate -------------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path) -> Self:
        """Create a directory-backed gate and its SQLite grant store.

        Creates `directory` if it does not exist; otherwise it must be empty.
        Intended for standalone deployments without a knowledge service.

        Raises:
            FileExistsError: If `directory` is non-empty.
        """
        where = Path(directory)
        where.mkdir(parents=True, exist_ok=True)
        if any(where.iterdir()):
            raise FileExistsError(f"{where} is not empty")
        SqliteGrantStore.create(where / GRANTS).close()
        return cls.open(where)

    @classmethod
    def open(cls, directory: str | Path) -> Self:
        """Open an existing directory-backed gate created by `create`."""
        store = SqliteGrantStore.open(Path(directory) / GRANTS)
        return cls(store, closing=store.close)

    def close(self) -> None:
        """Close the backing store if this gate opened it."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- owned nouns -----------------------------------------------------------------

    @contextmanager
    def own(self, owner: str, names: Iterable[str]) -> Iterator[None]:
        """Context manager registering `owner.name` nouns for the block's duration.

        While active, scopes targeting any other noun under `owner` raise
        `UnknownNounError`. Re-entering with the identical `names` set is a no-op.

        Raises:
            ValueError: If `owner` or any name is empty, contains `.`, or
                conflicts with a different noun set already registered for
                `owner`.
        """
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
        """Register the roles declared by `protocol`.

        Protocols are keyed by name, so multiple versions share role grants and
        the known role set is the union across all loaded versions.

        Raises:
            ValueError: If `protocol` is not a `Protocol` instance.
        """
        if not isinstance(protocol, Protocol):
            raise ValueError(f"a gate loads a protocol, not {protocol!r}")
        await asyncio.to_thread(self.store.learn, protocol.name, sorted(declared.name for declared in protocol.roles))

    async def forget(self, protocol: str) -> None:
        """Unregister all roles for `protocol`; existing grants remain in the store as stale."""
        await asyncio.to_thread(self.store.forget, protocol)

    async def roles(self) -> list[str]:
        """Return all loaded protocol roles formatted as `Protocol/role`."""
        return [f"{protocol}/{role}" for protocol, role in await asyncio.to_thread(self.store.roles)]

    async def validate_role(self, name: str) -> str:
        """Validate `name` via `check_role` against loaded protocols and return it."""
        return self.check_role(name, await self._known_roles())

    async def _known_roles(self) -> dict[str, set[str]]:
        known: dict[str, set[str]] = {}
        for protocol, role in await asyncio.to_thread(self.store.roles):
            known.setdefault(protocol, set()).add(role)
        return known

    def check_role(self, name: str, known: Mapping[str, Set[str]]) -> str:
        """Validate that `name` can hold grants and return it.

        A `Protocol/role` name must exist in `known`. Unqualified names (no `/`)
        are treated as deployment-defined roles and accepted without lookup.

        Raises:
            ValueError: If `name` is empty or has leading/trailing whitespace.
            UnknownRoleError: If `name` references an unloaded protocol or unknown role.
        """
        if name == "" or name != name.strip():
            raise ValueError(f"'{name}' is not the name of a role")
        protocol, slash, role = name.partition("/")
        if slash == "":
            return name
        if protocol not in known:
            raise UnknownRoleError(f"no protocol '{protocol}' is loaded, so there is no role '{name}'")
        if role not in known[protocol]:
            raise UnknownRoleError(f"'{role}' is not a role of protocol '{protocol}': {', '.join(sorted(known[protocol]))}")
        return name

    def validate_scope(self, text: str | Scope) -> Scope:
        """Parse and validate `text` as a `Scope`.

        Accepts `*`, any entity type in `self.nouns`, any registered noun under
        an owner in `self.owned`, or any noun whose owner has not registered
        with this gate.

        Raises:
            InvalidScopeError: If `text` is not a valid `noun:verb` string.
            UnknownNounError: If the noun is an unknown entity type or an
                unregistered name under a known owner.
        """
        scope = text if isinstance(text, Scope) else Scope.parse(text)
        if scope.noun == ANY:
            return scope
        owner, dot, name = scope.noun.partition(OWN)
        if dot == "":
            if scope.noun not in self.nouns:
                raise UnknownNounError(f"'{scope.noun}' of '{scope}' is not a noun here: {', '.join(sorted(self.nouns))}")
        elif owner in self.owned and name not in self.owned[owner]:
            raise UnknownNounError(f"'{scope.noun}' of '{scope}' is not a noun of '{owner}': it has {', '.join(sorted(self.owned[owner]))}")
        return scope

    # -- grants ------------------------------------------------------------------------

    async def grant(self, role: str, scope: str | Scope) -> None:
        """Grant `scope` to `role` after validating both (idempotent)."""
        role, scope = await self.validate_role(role), self.validate_scope(scope)
        await asyncio.to_thread(self.store.grant, role, str(scope))

    async def revoke(self, role: str, scope: str | Scope) -> None:
        """Revoke `scope` from `role` without validating either.

        Validation is skipped so stale grants can still be removed; revoking an
        absent grant is a no-op.
        """
        await asyncio.to_thread(self.store.revoke, role, str(scope))

    async def scopes(self, role: str) -> Scopes:
        """Return the `Scopes` granted to `role` (empty if none), raising `UnknownRoleError` if invalid."""
        return Scopes(await asyncio.to_thread(self.store.scopes, await self.validate_role(role)))

    async def effective_scopes(self, role: str) -> Scopes:
        """Return the `Scopes` currently held by `role`, or empty `Scopes` if unknown.

        Use at authorization checkpoints where an unknown role should simply
        hold no permissions rather than raise `UnknownRoleError`.
        """
        try:
            return await self.scopes(role)
        except UnknownRoleError:
            return Scopes()

    async def effective_scopes_for(self, roles: Iterable[str]) -> Scopes:
        """Return the union of `effective_scopes` across every role in `roles`."""
        combined: list[Scope] = []
        for role in roles:
            combined.extend(await self.effective_scopes(role))
        return Scopes(combined)

    async def grants(self) -> dict[str, Scopes]:
        """Return a mapping of every role with at least one grant to its `Scopes`."""
        found: dict[str, list[str]] = {}
        for role, scope in await asyncio.to_thread(self.store.grants):
            found.setdefault(role, []).append(scope)
        return {role: Scopes(scopes) for role, scopes in found.items()}

    async def stale(self) -> list[tuple[str, str]]:
        """Return `(role, scope)` grants no longer backed by loaded protocols or valid nouns.

        Diagnostic report only: stale grants do not block operations and cannot
        authorize any active entity type or role.
        """
        known = await self._known_roles()
        found = []
        for role, scope in await asyncio.to_thread(self.store.grants):
            try:
                self.check_role(role, known)
                self.validate_scope(scope)
            except (UnknownRoleError, ValueError):  # UnknownNounError and InvalidScopeError are both ValueErrors
                found.append((role, scope))
        return found
