"""The knowledge tools as a plugin: they are offered to the roles that an
agent fills.

    - id: knowledge-tools
      name: knowledge-tools
      config:
        roles: [Refund/support]

It needs the knowledge service and the runtime's ``Toolsets``.  Each role
that it names is one of the runtime's, and one that the gate has: the
knowledge service is asked for its scopes when the plugin is mounted, and
a role that it does not have is its error then, before anything starts.
Load the protocol into the gate first: ``python -m tinderbox.service
load``.
"""

from __future__ import annotations

from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.runtime import Toolsets
from tinderbox.service import KnowledgeService
from tinderbox.tools.knowledge import KnowledgeTools


class KnowledgeToolsConfig(PluginConfig):
    roles: list[str]
    """The roles that get the tools, each by the name of its protocol:
    ``Refund/support``."""
    prefix: str = "knowledge_"
    """What the name of each tool begins with."""
    descriptions: dict[str, str] = {}
    """What the model is told of a tool, under ``types``, ``get``,
    ``find``, ``search`` or ``neighbours``, in place of Tinderbox's."""
    limit: int = 20
    """How many entities a list gives when the model names no limit."""


class KnowledgeToolsFor(Plugin[KnowledgeToolsConfig]):
    """Offers the knowledge tools to some roles.

    A subclass can change a step: ``tools`` makes the toolset.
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
