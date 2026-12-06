"""Core `KnowledgeService` composing `KnowledgeBase`, `Gate`, and `Identity`.

Combines the three independent components without owning a store of its own or
depending on HTTP; transport surfaces such as `tinderbox.rest` forward caller
inputs to this service and serialize its responses.

    with KnowledgeService.open("deployment") as service:
        token = await service.token("desk-agent", key, "Refund/support")
        claims = await service.claims(token.text)
        view = await service.for_role(claims.role)      # role-scoped Knowledge view
        await view.find("Order")
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path
from types import TracebackType
from typing import Self

from tinderbox.gate import Gate, Scopes, SqliteGrantStore, UnknownRoleError
from tinderbox.identity import Claims, Identity, SqlitePrincipalStore, Token, Tokens
from tinderbox.knowledge import Knowledge, KnowledgeBase, Ontology, SqliteStore
from tinderbox.service.admin import OWNED, Administration, GatedAdministration, nouns
from tinderbox.service.gated import GatedKnowledge

KNOWLEDGE = "knowledge.sqlite"
GRANTS = "grants.sqlite"
PRINCIPALS = "principals.sqlite"
SECRET = "token.secret"
"""Filenames in a directory-backed deployment: one SQLite file per store plus
the token-signing secret."""


class RoleRemovedError(PermissionError):
    """Raised when a token's role no longer exists because its protocol was forgotten."""


class KnowledgeService:
    """Composed knowledge base, gate, and identity service.

    Works with any backing store implementations passed to the three components;
    `create` and `open` handle the standard directory layout with one SQLite
    file per store.

    `administration` exposes unauthenticated operator operations. Authenticated
    callers obtain role-scoped views via `for_role` and `administer`, evaluated
    against the gate's current grants at call time.

    Args:
        knowledge: Backing `KnowledgeBase`.
        gate: Service `Gate` (its `nouns` and `owned` entries are initialized
            from `knowledge.ontology` and `OWNED`).
        identity: Service `Identity`.
        closing: Optional teardown callback invoked by `close`.
    """

    def __init__(self, knowledge: KnowledgeBase, gate: Gate, identity: Identity, *, closing: Callable[[], None] | None = None) -> None:
        self.knowledge = knowledge
        self.gate = gate
        self.identity = identity
        self.administration = Administration(knowledge, gate, identity)
        # Sync gate nouns with the active ontology and register service-owned nouns.
        gate.nouns = nouns(knowledge.ontology)
        gate.owned.update(OWNED)
        self._closing = closing

    # -- directory-backed deployment -------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path, ontology: Ontology) -> Self:
        """Create a new deployment in `directory` with `ontology`.

        Creates `directory` if it does not exist; otherwise it must be empty.
        Initializes SQLite stores for all three components, loads `ontology` into
        the knowledge store, and writes a fresh signing secret to an owner-only
        file (`0600`).

        Raises:
            FileExistsError: If `directory` is non-empty.
        """
        where = Path(directory)
        where.mkdir(parents=True, exist_ok=True)
        if any(where.iterdir()):
            raise FileExistsError(f"{where} is not empty")
        secret = os.open(where / SECRET, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(secret, "w") as file:
            file.write(Tokens.new_secret())
        knowledge, grants, principals = SqliteStore.create(where / KNOWLEDGE), SqliteGrantStore.create(where / GRANTS), SqlitePrincipalStore.create(where / PRINCIPALS)
        KnowledgeBase.create(knowledge, ontology)
        return cls._assemble(where, knowledge, grants, principals)

    @classmethod
    def open(cls, directory: str | Path) -> Self:
        """Open an existing deployment in `directory` created by `create`.

        Raises:
            FileNotFoundError: If `directory` lacks the signing secret or any store file.
        """
        where = Path(directory)
        if not (where / SECRET).is_file():
            raise FileNotFoundError(f"{where} is no deployment: it has no {SECRET}")
        return cls._assemble(where, SqliteStore.open(where / KNOWLEDGE), SqliteGrantStore.open(where / GRANTS), SqlitePrincipalStore.open(where / PRINCIPALS))

    @classmethod
    def _assemble(cls, directory: Path, knowledge: SqliteStore, grants: SqliteGrantStore, principals: SqlitePrincipalStore) -> Self:
        def closing() -> None:
            for store in (knowledge, grants, principals):
                store.close()

        tokens = Tokens((directory / SECRET).read_text().strip())
        return cls(KnowledgeBase(knowledge), Gate(grants, nouns=()), Identity(principals, tokens), closing=closing)

    def close(self) -> None:
        """Close all backing stores if this service opened them."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- authentication --------------------------------------------------------------

    async def token(self, name: str, key: str, role: str | None = None) -> Token:
        """Authenticate `name` with `key` and issue a `Token` for `role`."""
        return await self.identity.token(name, key, role)

    async def claims(self, token: str) -> Claims:
        """Validate `token` and return its `Claims`."""
        return await self.identity.claims(token)

    # -- authorization ---------------------------------------------------------------

    async def scopes(self, role: str) -> Scopes:
        """Return the current `Scopes` granted to `role`.

        Raises:
            RoleRemovedError: If `role` is no longer registered in the gate.
        """
        try:
            return await self.gate.scopes(role)
        except UnknownRoleError as error:
            raise RoleRemovedError(f"'{role}' is no role any more") from error

    async def for_role(self, role: str) -> Knowledge:
        """Return a `GatedKnowledge` view scoped to `role`'s current grants."""
        return GatedKnowledge(self.knowledge, await self.scopes(role))

    async def scopes_for(self, roles: Iterable[str]) -> Scopes:
        """Return the union of current `Scopes` granted to every active role in `roles`.

        Raises:
            RoleRemovedError: If none of the given roles remain registered in the gate.
        """
        role_list = list(roles)
        combined = []
        active = 0
        last_removed: RoleRemovedError | None = None
        for role in role_list:
            try:
                combined.extend(await self.scopes(role))
                active += 1
            except RoleRemovedError as error:
                last_removed = error
        if active == 0 and last_removed is not None:
            raise last_removed
        return Scopes(combined)

    async def for_roles(self, roles: Iterable[str]) -> Knowledge:
        """Return a `GatedKnowledge` view scoped to the union of grants across `roles`."""
        return GatedKnowledge(self.knowledge, await self.scopes_for(roles))

    async def administer(self, role: str) -> GatedAdministration:
        """Return a `GatedAdministration` view scoped to `role`'s current grants."""
        return GatedAdministration(self.administration, await self.scopes(role))

    async def administer_for(self, roles: Iterable[str]) -> GatedAdministration:
        """Return a `GatedAdministration` view scoped to the union of grants across `roles`."""
        return GatedAdministration(self.administration, await self.scopes_for(roles))
