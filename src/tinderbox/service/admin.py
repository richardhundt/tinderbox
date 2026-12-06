"""The administration of a knowledge service: its ontology, the roles and
their grants, and the principals.

``Administration`` performs each operation without checking the caller:
it is for the operator, who has the files anyway.  ``GatedAdministration``
has the same methods behind some scopes, on nouns that the pieces own,
each named with its piece's name:

    knowledge.ontology:write       replace the ontology
    gate.grants:read               see the roles, the grants and what is stale
    gate.grants:write              load and forget a protocol; grant and revoke
    identity.principals:read       see the principals and their roles
    identity.principals:write      add, rekey and remove a principal; bind and unbind

A scope must name one of these nouns explicitly: ``*:write`` covers every
entity type and none of these nouns.  The label of an entity type does not
have a dot, so no type has the name of one of these nouns.
"""

from __future__ import annotations

import flint.document

from tinderbox.gate import READ, WRITE, Gate, Scopes
from tinderbox.identity import Identity, Principal
from tinderbox.knowledge import KnowledgeBase, Ontology

ONTOLOGY = "knowledge.ontology"
GRANTS = "gate.grants"
PRINCIPALS = "identity.principals"

OWNED: dict[str, frozenset[str]] = {
    "knowledge": frozenset({"ontology", "marks"}),
    "gate": frozenset({"grants"}),
    "identity": frozenset({"principals"}),
}
"""The nouns that the three pieces own, keyed by each piece's name: the
nouns that guard the administration, and the knowledge base's marks.  The
service tells its gate about these nouns, so granting a scope on another
noun of one of these pieces raises ``UnknownNoun``."""


def nouns(ontology: Ontology) -> frozenset[str]:
    """Return the entity types of *ontology*: the nouns that a scope of
    the service can name, besides the pieces' own nouns."""
    return frozenset(one.label for one in ontology.entity_types)


class Administration:
    """The operations that an operator performs on a knowledge service.
    The class does not check the caller."""

    def __init__(self, knowledge: KnowledgeBase, gate: Gate, identity: Identity) -> None:
        self.knowledge = knowledge
        self.gate = gate
        self.identity = identity

    # -- the ontology ------------------------------------------------------------------

    async def replace_ontology(self, ontology: Ontology) -> None:
        """Make *ontology* the ontology, when the knowledge base's contents
        fit it.  The gate's nouns follow the new ontology, so a grant on a
        type that is gone becomes stale."""
        found = nouns(ontology)
        await self.knowledge.replace(ontology)
        self.gate.nouns = found

    # -- roles and grants --------------------------------------------------------------

    async def load(self, document: object) -> str:
        """Load a protocol from its document, as flint-lang's loader reads
        it.  The loader refuses the document unless a verdict in it shows
        that the protocol is safe.  The protocol's roles can then hold
        grants.  Return the protocol's name."""
        protocol = flint.document.load(document)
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
        """Create a principal and return its key.  This is the only time
        that the key is returned."""
        return await self.identity.add(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        return await self.identity.rekey(name, key)

    async def remove(self, name: str) -> None:
        await self.identity.remove(name)

    async def bind(self, name: str, role: str) -> None:
        """Let the principal act as *role*, which must be a role that the
        gate has."""
        await self.identity.bind(name, await self.gate.role(role))

    async def unbind(self, name: str, role: str) -> None:
        await self.identity.unbind(name, role)

    async def principals(self) -> list[Principal]:
        return await self.identity.principals()


class GatedAdministration:
    """The administration behind some scopes: the same methods, each of
    which raises ``Refused`` unless a scope allows it."""

    def __init__(self, administration: Administration, scopes: Scopes) -> None:
        self.administration = administration
        self.scopes = scopes

    def need(self, verb: str, noun: str) -> None:
        """Raise ``Refused`` unless a scope names *noun* and allows *verb*.
        A ``*`` for the noun covers every entity type and does not reach a
        piece's own noun.  Otherwise a caller who may write every type
        could grant itself the rest."""
        self.scopes.need(verb, noun)

    async def replace_ontology(self, ontology: Ontology) -> None:
        self.need(WRITE, ONTOLOGY)
        await self.administration.replace_ontology(ontology)

    async def load(self, document: object) -> str:
        self.need(WRITE, GRANTS)
        return await self.administration.load(document)

    async def forget(self, protocol: str) -> None:
        self.need(WRITE, GRANTS)
        await self.administration.forget(protocol)

    async def roles(self) -> list[str]:
        self.need(READ, GRANTS)
        return await self.administration.roles()

    async def grant(self, role: str, scope: str) -> None:
        self.need(WRITE, GRANTS)
        await self.administration.grant(role, scope)

    async def revoke(self, role: str, scope: str) -> None:
        self.need(WRITE, GRANTS)
        await self.administration.revoke(role, scope)

    async def grants(self) -> dict[str, Scopes]:
        self.need(READ, GRANTS)
        return await self.administration.grants()

    async def stale(self) -> list[tuple[str, str]]:
        self.need(READ, GRANTS)
        return await self.administration.stale()

    async def add(self, name: str, key: str | None = None) -> str:
        self.need(WRITE, PRINCIPALS)
        return await self.administration.add(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        self.need(WRITE, PRINCIPALS)
        return await self.administration.rekey(name, key)

    async def remove(self, name: str) -> None:
        self.need(WRITE, PRINCIPALS)
        await self.administration.remove(name)

    async def bind(self, name: str, role: str) -> None:
        self.need(WRITE, PRINCIPALS)
        await self.administration.bind(name, role)

    async def unbind(self, name: str, role: str) -> None:
        self.need(WRITE, PRINCIPALS)
        await self.administration.unbind(name, role)

    async def principals(self) -> list[Principal]:
        self.need(READ, PRINCIPALS)
        return await self.administration.principals()
