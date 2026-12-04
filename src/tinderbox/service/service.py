"""The knowledge service: a knowledge base for agents.

It combines three pieces that know nothing of each other: the knowledge
base, the gate and identity.  It keeps no store of its own and knows no
HTTP: a surface, ``tinderbox.rest`` for one, hands it what a caller sent
and gives back what it answers.

    with KnowledgeService.open("deployment") as service:
        token = await service.token("desk-agent", key, "Refund/support")
        claims = await service.claims(token.text)
        seen = await service.seen(claims.role)          # the knowledge, as that role may see it
        await seen.find("Order")
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Self

from tinderbox.gate import Gate, Scopes, SqliteGrantStore, UnknownRole
from tinderbox.identity import Claims, Identity, SqlitePrincipalStore, Token, Tokens
from tinderbox.knowledge import Knowledge, KnowledgeBase, Ontology, SqliteStore
from tinderbox.service.admin import OWNED, Administration, GatedAdministration, nouns
from tinderbox.service.gated import GatedKnowledge

KNOWLEDGE = "knowledge.sqlite"
GRANTS = "grants.sqlite"
PRINCIPALS = "principals.sqlite"
SECRET = "token.secret"
"""The files of a deployment in a directory: one for each store, and the
secret that signs tokens."""


class RoleGone(PermissionError):
    """The role of a token is no role any more: its protocol was
    forgotten."""


class KnowledgeService:
    """A knowledge base, the gate in front of it, and who may pass.

    It is made from the three pieces, whatever their stores are.  ``open``
    and ``create`` are for the usual case, a directory with a SQLite file
    for each store; another database is three other stores handed to the
    pieces, and nothing here changes.

    ``administration`` is the operator's and asks nobody.  A caller with a
    token gets ``seen`` and ``administer``, each behind the scopes of its
    role, as the gate has them at that moment.
    """

    def __init__(self, knowledge: KnowledgeBase, gate: Gate, identity: Identity, *, closing: Callable[[], None] | None = None) -> None:
        self.knowledge = knowledge
        self.gate = gate
        self.identity = identity
        self.administration = Administration(knowledge, gate, identity)
        # What a scope can name follows the ontology, here and at each replace; and the pieces' own nouns are these.
        gate.nouns = nouns(knowledge.ontology)
        gate.owned.update(OWNED)
        self._closing = closing

    # -- a deployment in a directory ---------------------------------------------------

    @classmethod
    def create(cls, directory: str | Path, ontology: Ontology) -> Self:
        """A new deployment in *directory*, which is made, or is empty: a
        store for each piece, the ontology in the knowledge store, and a
        new secret that only its owner can read."""
        where = Path(directory)
        where.mkdir(parents=True, exist_ok=True)
        if any(where.iterdir()):
            raise FileExistsError(f"{where} is not empty")
        secret = os.open(where / SECRET, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(secret, "w") as file:
            file.write(Tokens.new_secret())
        knowledge, grants, principals = SqliteStore.create(where / KNOWLEDGE), SqliteGrantStore.create(where / GRANTS), SqlitePrincipalStore.create(where / PRINCIPALS)
        KnowledgeBase.create(knowledge, ontology)
        return cls._over(where, knowledge, grants, principals)

    @classmethod
    def open(cls, directory: str | Path) -> Self:
        """The deployment in *directory*, which ``create`` made."""
        where = Path(directory)
        if not (where / SECRET).is_file():
            raise FileNotFoundError(f"{where} is no deployment: it has no {SECRET}")
        return cls._over(where, SqliteStore.open(where / KNOWLEDGE), SqliteGrantStore.open(where / GRANTS), SqlitePrincipalStore.open(where / PRINCIPALS))

    @classmethod
    def _over(cls, where: Path, knowledge: SqliteStore, grants: SqliteGrantStore, principals: SqlitePrincipalStore) -> Self:
        def closing() -> None:
            for store in (knowledge, grants, principals):
                store.close()

        tokens = Tokens((where / SECRET).read_text().strip())
        return cls(KnowledgeBase(knowledge), Gate(grants, nouns=()), Identity(principals, tokens), closing=closing)

    def close(self) -> None:
        """Close the stores, when this service opened them."""
        if self._closing is not None:
            self._closing()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    # -- who is asking -----------------------------------------------------------------

    async def token(self, name: str, key: str, role: str | None = None) -> Token:
        """A token for a principal in a role that it may act in."""
        return await self.identity.token(name, key, role)

    async def claims(self, token: str) -> Claims:
        """Who a token says is asking, and in which role."""
        return await self.identity.claims(token)

    # -- what a role may do ------------------------------------------------------------

    async def scopes(self, role: str) -> Scopes:
        """The scopes of *role* now.  ``RoleGone`` for a role that the gate
        does not have any more."""
        try:
            return await self.gate.scopes(role)
        except UnknownRole as error:
            raise RoleGone(f"'{role}' is no role any more") from error

    async def seen(self, role: str) -> Knowledge:
        """The knowledge base, as *role* may read and write it."""
        return GatedKnowledge(self.knowledge, await self.scopes(role))

    async def administer(self, role: str) -> GatedAdministration:
        """The administration, as *role* may use it."""
        return GatedAdministration(self.administration, await self.scopes(role))
