"""The knowledge service as a plugin.

    - id: knowledge
      name: knowledge-server
      config:
        directory: kb          # a deployment that `python -m tinderbox.service create` made

It opens the deployment when it is mounted, provides ``KnowledgeService``
and the ``Identity`` of the deployment, and closes the deployment when it
is unmounted.
"""

from __future__ import annotations

from pathlib import Path

from tinderbox.identity import Identity
from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.service.service import KnowledgeService


class KnowledgeServerConfig(PluginConfig):
    directory: Path
    """The directory of the deployment.  A path that does not start at the
    root is taken from the directory of the deployment file."""


class KnowledgeServer(Plugin[KnowledgeServerConfig]):
    """Provides the knowledge service of a directory, and its identity:
    the principals of that directory and the tokens that it signs.  So
    whatever else the deployment has signs its callers in the same way."""

    provides = (KnowledgeService, Identity)

    async def mount(self, ctx: Context) -> None:
        service = await ctx.enter(KnowledgeService.open(ctx.root / self.config.directory))
        ctx.provide(KnowledgeService, service)
        ctx.provide(Identity, service.identity)
