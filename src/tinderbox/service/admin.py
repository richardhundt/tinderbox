"""Administrative operations for a knowledge service: ontology, grants, and principals.

`Administration` executes operations directly for local operators who control
the deployment files. `GatedAdministration` wraps the same API behind explicit
owned-noun scopes prefixed by each component's name:

    knowledge.ontology:write       replace the ontology
    gate.grants:read               list roles, grants, and stale grants
    gate.grants:write              load/forget protocols; grant/revoke scopes
    identity.principals:read       list principals and their roles
    identity.principals:write      add/rekey/remove principals; bind/unbind roles

Wildcards such as `*:write` cover only ontology entity types and never match
these dot-qualified nouns (entity-type labels never contain `.`).
"""

from __future__ import annotations

import charter.protocol

from tinderbox.gate import READ, WRITE, Gate, Scopes
from tinderbox.identity import Identity, Principal
from tinderbox.knowledge import KnowledgeBase, Ontology

ONTOLOGY = "knowledge.ontology"
GRANTS = "gate.grants"
PRINCIPALS = "identity.principals"

OWNED: dict[str, frozenset[str]] = {
    "knowledge": frozenset({"ontology", "marks", "silver", "gold"}),
    "gate": frozenset({"grants"}),
    "identity": frozenset({"principals"}),
}
"""Owned nouns registered with the service's gate, keyed by component name.

Covers administrative nouns and knowledge-base marks. Registering them ensures
that granting an unknown noun under any of these prefixes raises `UnknownNounError`.
"""


def nouns(ontology: Ontology) -> frozenset[str]:
    """Return the entity-type labels defined in `ontology` as a `frozenset`."""
    return frozenset(one.label for one in ontology.entity_types)


class Administration:
    """Unauthenticated operator API for managing a knowledge service.

    Args:
        knowledge: Backing `KnowledgeBase`.
        gate: Service `Gate`.
        identity: Service `Identity`.
    """

    def __init__(self, knowledge: KnowledgeBase, gate: Gate, identity: Identity) -> None:
        self.knowledge = knowledge
        self.gate = gate
        self.identity = identity

    # -- ontology --------------------------------------------------------------------

    async def replace_ontology(self, ontology: Ontology) -> None:
        """Replace the active ontology if existing knowledge-base data conforms to it.

        Updates `gate.nouns` to the new entity types so grants on removed types
        become stale.
        """
        found = nouns(ontology)
        await self.knowledge.replace(ontology)
        self.gate.nouns = found

    # -- roles and grants --------------------------------------------------------------

    async def load(self, document: object) -> str:
        """Load a protocol document via `charter.protocol.load` and register its roles.

        `charter.protocol.load` rejects documents without a passing safety verdict.

        Returns:
            The loaded protocol's name.
        """
        protocol = charter.protocol.load(document)
        await self.gate.load(protocol)
        return protocol.name

    async def forget(self, protocol: str) -> None:
        await self.gate.forget(protocol)

    async def roles(self) -> list[str]:
        return await self.gate.roles()

    async def grant(self, role: str, scope: str) -> None:
        await self.gate.grant(role, scope)

    async def revoke(self, role: str, scope: str) -> None:
        await self.gate.revoke(role, scope)

    async def grants(self) -> dict[str, Scopes]:
        return await self.gate.grants()

    async def stale(self) -> list[tuple[str, str]]:
        return await self.gate.stale()

    # -- principals --------------------------------------------------------------------

    async def add(self, name: str, key: str | None = None) -> str:
        """Create principal `name` and return its key (shown once)."""
        return await self.identity.add(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        return await self.identity.rekey(name, key)

    async def remove(self, name: str) -> None:
        await self.identity.remove(name)

    async def bind(self, name: str, role: str) -> None:
        """Bind principal `name` to `role`, verifying via the gate that `role` exists."""
        await self.identity.bind(name, await self.gate.validate_role(role))

    async def unbind(self, name: str, role: str) -> None:
        await self.identity.unbind(name, role)

    async def principals(self) -> list[Principal]:
        return await self.identity.principals()


class GatedAdministration:
    """Scope-enforced wrapper around `Administration`.

    Exposes the same methods as `Administration`, raising `PermissionDeniedError` unless the
    caller's `Scopes` permit the corresponding owned-noun operation.

    Args:
        administration: Underlying `Administration` instance.
        scopes: Caller's active `Scopes`.
    """

    def __init__(self, administration: Administration, scopes: Scopes) -> None:
        self.administration = administration
        self.scopes = scopes

    def require(self, verb: str, noun: str) -> None:
        """Require `verb` on owned noun `noun`, raising `PermissionDeniedError` if not permitted.

        Because `*` covers only entity types, administrative operations always
        require an explicit grant on the owned noun so broad entity write
        access cannot escalate privileges.
        """
        self.scopes.require(verb, noun)

    async def replace_ontology(self, ontology: Ontology) -> None:
        self.require(WRITE, ONTOLOGY)
        await self.administration.replace_ontology(ontology)

    async def load(self, document: object) -> str:
        self.require(WRITE, GRANTS)
        return await self.administration.load(document)

    async def forget(self, protocol: str) -> None:
        self.require(WRITE, GRANTS)
        await self.administration.forget(protocol)

    async def roles(self) -> list[str]:
        self.require(READ, GRANTS)
        return await self.administration.roles()

    async def grant(self, role: str, scope: str) -> None:
        self.require(WRITE, GRANTS)
        await self.administration.grant(role, scope)

    async def revoke(self, role: str, scope: str) -> None:
        self.require(WRITE, GRANTS)
        await self.administration.revoke(role, scope)

    async def grants(self) -> dict[str, Scopes]:
        self.require(READ, GRANTS)
        return await self.administration.grants()

    async def stale(self) -> list[tuple[str, str]]:
        self.require(READ, GRANTS)
        return await self.administration.stale()

    async def add(self, name: str, key: str | None = None) -> str:
        self.require(WRITE, PRINCIPALS)
        return await self.administration.add(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        self.require(WRITE, PRINCIPALS)
        return await self.administration.rekey(name, key)

    async def remove(self, name: str) -> None:
        self.require(WRITE, PRINCIPALS)
        await self.administration.remove(name)

    async def bind(self, name: str, role: str) -> None:
        self.require(WRITE, PRINCIPALS)
        await self.administration.bind(name, role)

    async def unbind(self, name: str, role: str) -> None:
        self.require(WRITE, PRINCIPALS)
        await self.administration.unbind(name, role)

    async def principals(self) -> list[Principal]:
        self.require(READ, PRINCIPALS)
        return await self.administration.principals()
