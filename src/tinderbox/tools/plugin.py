"""Firebox plugin ``knowledge-tools`` exposing ``KnowledgeTools`` to configured roles.

    - id: knowledge-tools
      name: knowledge-tools
      config:
        roles: [Refund/support]

Requires ``KnowledgeService`` and ``tinderbox.runtime.Toolsets``. Every
configured role must exist in both the runtime and the gate. During ``mount``,
the plugin queries ``KnowledgeService`` for each role's scopes so missing gate
registrations fail fast at startup. Load protocols into the gate first via
``python -m tinderbox.service load``.
"""

from __future__ import annotations

from firebox import Context, Plugin, PluginConfig
from tinderbox.knowledge import AuthorityTier
from tinderbox.runtime import Toolsets
from tinderbox.service import KnowledgeService
from tinderbox.tools.knowledge import KnowledgeTools


class KnowledgeToolsConfig(PluginConfig):
    """Configuration for the ``knowledge-tools`` plugin."""

    roles: list[str]
    """Protocol-qualified roles receiving the tools (e.g., ``Refund/support``)."""
    prefix: str = "knowledge_"
    """Prefix prepended to registered tool names."""
    descriptions: dict[str, str] = {}
    """Overrides for default tool descriptions, keyed by ``types``, ``get``, ``find``, ``search``, or ``neighbours``."""
    limit: int = 20
    """Default maximum number of entities returned when the model omits a limit."""
    include_types: bool = True
    """Whether to register the ``<prefix>types`` schema-inspection tool."""
    min_tier: AuthorityTier | None = None
    """Optional minimum medallion authority tier visible to these roles."""
    active_only: bool = False
    """If ``True``, excludes expired, revoked, and superseded records from reads."""
    scopes: list[str] | None = None
    """Optional knowledge-graph scope partition restricting every read tool call."""


class KnowledgeToolsPlugin(Plugin[KnowledgeToolsConfig]):
    """Firebox plugin that offers ``KnowledgeTools`` to configured roles.

    Subclass hooks:
        Override ``tools`` to customize ``KnowledgeTools`` construction.
    """

    needs = (KnowledgeService, Toolsets)

    async def mount(self, ctx: Context) -> None:
        service = ctx.get(KnowledgeService)
        await ctx.enter(ctx.get(Toolsets).offer(self.config.roles, self.tools(service)))
        for role in self.config.roles:
            await service.scopes(role)

    def tools(self, service: KnowledgeService) -> KnowledgeTools:
        """Construct the ``KnowledgeTools`` toolset backed by ``service``."""
        return KnowledgeTools(
            service,
            prefix=self.config.prefix,
            descriptions=self.config.descriptions,
            limit=self.config.limit,
            include_types=self.config.include_types,
            min_tier=self.config.min_tier,
            active_only=self.config.active_only,
            scopes=self.config.scopes,
        )
