"""Knowledge service combining `KnowledgeBase`, `Gate`, and `Identity`.

    service = KnowledgeService.create("deployment", ontology)     # stores + signing secret
    service = KnowledgeService.open("deployment")

    await service.administration.load(document)                   # operator API (unauthenticated)
    await service.administration.grant("Refund/support", "Order:read")
    key = await service.administration.add("desk-agent")
    await service.administration.bind("desk-agent", "Refund/support")

    token = await service.token("desk-agent", key)                # authenticate caller
    claims = await service.claims(token.text)
    view = await service.for_role(claims.role)                    # role-scoped Knowledge view
    await view.find("Order")

Layer boundary: service (not a component). A component owns a single concern and its
own store without importing other components; a service composes components without
adding a store of its own, contributing only the integration glue
(`GatedKnowledge` maps knowledge-base operations to gate scopes).

Transport-agnostic: this package has no HTTP dependency. `tinderbox.rest`
exposes an HTTP surface over it, actor tools call it in-process, and
`python -m tinderbox.service` provides the operator CLI. See `docs/server.md`
for rules, design choices, and limits.
"""

from tinderbox.service.admin import GRANTS, ONTOLOGY, OWNED, PRINCIPALS, Administration, GatedAdministration, nouns
from tinderbox.service.gated import GOLD, MARKS, SILVER, GatedKnowledge, PermissionDeniedError
from tinderbox.service.plugin import KnowledgeServer, KnowledgeServerConfig
from tinderbox.service.service import KnowledgeService, RoleRemovedError

__all__ = ["Administration", "GOLD", "GRANTS", "GatedAdministration", "GatedKnowledge", "KnowledgeServer", "KnowledgeServerConfig", "KnowledgeService", "MARKS", "ONTOLOGY", "OWNED", "PRINCIPALS", "PermissionDeniedError", "RoleRemovedError", "SILVER", "nouns"]
