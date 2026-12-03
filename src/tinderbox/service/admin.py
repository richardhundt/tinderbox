"""The administration of a knowledge service: its ontology, the roles and
their grants, and the principals.

``Administration`` does each thing and asks nobody: it is the operator's,
who has the files anyway.  ``GatedAdministration`` has the same methods
behind some scopes, on three nouns that the service keeps for itself:

    ontology:write       replace the ontology
    grants:read          see the roles, the grants and what is stale
    grants:write         load and forget a protocol; grant and revoke
    principals:read      see the principals and their roles
    principals:write     add, rekey and remove a principal; bind and unbind

A scope names one of these nouns itself: ``*:write`` is every entity type,
and none of these.
"""

from __future__ import annotations

import flint.document

from tinderbox.gate import READ, WRITE, Gate, Scopes
from tinderbox.identity import Identity, Principal
from tinderbox.knowledge import KnowledgeBase, Ontology, Unfit
from tinderbox.service.gated import MARKS, Refused

ONTOLOGY = "ontology"
GRANTS = "grants"
PRINCIPALS = "principals"
RESERVED = frozenset({ONTOLOGY, GRANTS, PRINCIPALS, MARKS})
"""The nouns of the service's own administration.  An entity type cannot
have one of these names."""


def nouns(ontology: Ontology) -> frozenset[str]:
    """What a scope of the service can name: each entity type of
    *ontology*, and the service's own nouns.  ``Unfit`` for an ontology
    with a type of one of those names."""
    labels = {one.label for one in ontology.entity_types}
    taken = sorted(labels & RESERVED)
    if len(taken) > 0:
        raise Unfit(f"an entity type cannot be named {', '.join(repr(name) for name in taken)}: the service keeps that name for itself")
    return frozenset(labels | RESERVED)


class Administration:
    """What an operator does to a knowledge service.  Nothing is asked of
    the caller."""

    def __init__(self, knowledge: KnowledgeBase, gate: Gate, identity: Identity) -> None:
        self.knowledge = knowledge
        self.gate = gate
        self.identity = identity

    # -- the ontology ------------------------------------------------------------------

    async def replace_ontology(self, ontology: Ontology) -> None:
        """Make *ontology* the ontology, when what is there fits it.  The
        nouns of the gate follow; a grant on a type that is gone is then
        stale."""
        found = nouns(ontology)
        await self.knowledge.replace(ontology)
        self.gate.nouns = found

    # -- roles and grants --------------------------------------------------------------

    async def load(self, document: object) -> str:
        """Load a protocol from its document, as flint-lang's loader reads
        it: refused unless a verdict in it shows the protocol safe.  Its
        roles can then hold grants.  The name of the protocol comes back."""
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
        """Make a principal.  Its key comes back, this once."""
        return await self.identity.add(name, key)

    async def rekey(self, name: str, key: str | None = None) -> str:
        return await self.identity.rekey(name, key)

    async def remove(self, name: str) -> None:
        await self.identity.remove(name)

    async def bind(self, name: str, role: str) -> None:
        """Let the principal act as *role*, which is a role that the gate
        has."""
        await self.identity.bind(name, await self.gate.role(role))

    async def unbind(self, name: str, role: str) -> None:
        await self.identity.unbind(name, role)

    async def principals(self) -> list[Principal]:
        return await self.identity.principals()


class GatedAdministration:
    """The administration, behind some scopes: the same methods, each
    ``Refused`` unless a scope allows it."""

    def __init__(self, administration: Administration, scopes: Scopes) -> None:
        self.administration = administration
        self.scopes = scopes

    def need(self, verb: str, noun: str) -> None:
        """``Refused``, unless a scope names *noun* itself and allows
        *verb*.  A ``*`` for the noun is every entity type and does not
        reach here: or whoever may write every type could grant itself
        the rest."""
        if not any(one.noun == noun and one.allows(verb, noun) for one in self.scopes):
            raise Refused(verb, noun)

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
