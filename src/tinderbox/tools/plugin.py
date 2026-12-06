"""The knowledge tools as a plugin, which offers them to the roles that an
agent acts as.

    - id: knowledge-tools
      name: knowledge-tools
      config:
        roles: [Refund/support]

It needs the knowledge service and the runtime's ``Toolsets``.  Each role
that it names must be one of the runtime's and one that the gate has.
When the plugin is mounted, it asks the knowledge service for the scopes
of each role.  For a role that the gate does not have, the service raises
its error then, before anything starts.  So load the protocol into the
gate first: ``python -m tinderbox.service load``.
"""

from __future__ import annotations

from firebox import Context, Plugin, PluginConfig
from tinderbox.runtime import Toolsets
from tinderbox.service import KnowledgeService
from tinderbox.tools.knowledge import KnowledgeTools


class KnowledgeToolsConfig(PluginConfig):
    roles: list[str]
    """The roles that get the tools, each qualified by the name of its
    protocol: ``Refund/support``."""
    prefix: str = "knowledge_"
    """What the name of each tool begins with."""
    descriptions: dict[str, str] = {}
    """Descriptions of tools that the model is shown in place of
    Tinderbox's, keyed by ``types``, ``get``, ``find``, ``search`` or
    ``neighbours``."""
    limit: int = 20
    """How many entities a list returns when the model does not give a
    limit."""


class KnowledgeToolsFor(Plugin[KnowledgeToolsConfig]):
    """Offers the knowledge tools to some roles.

    A subclass can override ``tools``, which makes the toolset.
    """

    needs = (KnowledgeService, Toolsets)

    async def mount(self, ctx: Context) -> None:
        service = ctx.get(KnowledgeService)
        await ctx.enter(ctx.get(Toolsets).offer(self.config.roles, self.tools(service)))
        for role in self.config.roles:
            await service.scopes(role)

    def tools(self, service: KnowledgeService) -> KnowledgeTools:
        """The tools over *service*."""
        return KnowledgeTools(service, prefix=self.config.prefix, descriptions=self.config.descriptions, limit=self.config.limit)
