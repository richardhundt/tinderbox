"""The knowledge service: a knowledge base for agents.

    service = KnowledgeService.create("deployment", ontology)     # a file for each store, and a secret
    service = KnowledgeService.open("deployment")

    await service.administration.load(document)                   # the operator's: asks nobody
    await service.administration.grant("Refund/support", "Order:read")
    key = await service.administration.add("desk-agent")
    await service.administration.bind("desk-agent", "Refund/support")

    token = await service.token("desk-agent", key)                # who is asking
    claims = await service.claims(token.text)
    seen = await service.seen(claims.role)                        # the knowledge, as that role may see it
    await seen.find("Order")

This is not a piece.  A piece has one concern and a store of its own, and
imports no other piece.  A service combines pieces: it imports them, it
keeps no store, and what it adds is only what the combination needs.
``GatedKnowledge`` is that: what a read and a write of the knowledge base
take of the gate's scopes.

It knows no HTTP.  ``tinderbox.rest`` is a surface over it, and a
filler's tools use it in process.  ``python -m tinderbox.service`` has the
operator's commands.  ``docs/server.md`` has the rules, the choices and
the limits.
"""

from tinderbox.service.admin import GRANTS, ONTOLOGY, PRINCIPALS, RESERVED, Administration, GatedAdministration, nouns
from tinderbox.service.gated import MARKS, GatedKnowledge, Refused
from tinderbox.service.plugin import KnowledgeServer, KnowledgeServerConfig
from tinderbox.service.service import KnowledgeService, RoleGone

__all__ = ["Administration", "GRANTS", "GatedAdministration", "GatedKnowledge", "KnowledgeServer", "KnowledgeServerConfig", "KnowledgeService", "MARKS", "ONTOLOGY", "PRINCIPALS", "RESERVED", "Refused", "RoleGone", "nouns"]
