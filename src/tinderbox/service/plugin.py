"""The knowledge service as a plugin.

    - id: knowledge
      name: knowledge-server
      config:
        directory: kb          # a deployment that `python -m tinderbox.service create` made

When the plugin is mounted, it opens the deployment and provides
``KnowledgeService`` and the deployment's ``Identity``.  When the plugin is
unmounted, it closes the deployment.
"""

from __future__ import annotations

from pathlib import Path

from tinderbox.gate import Gate
from tinderbox.identity import Identity
from firebox import Context, Plugin, PluginConfig
from tinderbox.service.service import KnowledgeService


class KnowledgeServerConfig(PluginConfig):
    directory: Path
    """The directory of the deployment.  A relative path is resolved
    against the directory of the deployment file."""


class KnowledgeServer(Plugin[KnowledgeServerConfig]):
    """Provides the knowledge service of a directory, with its identity
    and its gate: the principals of that directory, the tokens that it
    signs, and the scopes of each role.  So every other part of the
    deployment signs its callers in the same way, and asks the same gate
    what each caller may do."""

    provides = (KnowledgeService, Identity, Gate)

    async def mount(self, ctx: Context) -> None:
        service = await ctx.enter(KnowledgeService.open(ctx.root / self.config.directory))
        ctx.provide(KnowledgeService, service)
        ctx.provide(Identity, service.identity)
        ctx.provide(Gate, service.gate)
