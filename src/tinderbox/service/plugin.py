"""Firebox plugin exposing a directory-backed `KnowledgeService`.

    - id: knowledge
      name: knowledge-server
      config:
        directory: kb          # deployment created by `python -m tinderbox.service create`

On mount, opens the deployment and provides `KnowledgeService`, `Identity`, and
`Gate` to the runtime context; closes the deployment on unmount.
"""

from __future__ import annotations

from pathlib import Path

from tinderbox.gate import Gate
from tinderbox.identity import Identity
from firebox import Context, Plugin, PluginConfig
from tinderbox.service.service import KnowledgeService


class KnowledgeServerConfig(PluginConfig):
    directory: Path
    """Deployment directory path; relative paths resolve against the deployment file's directory."""


class KnowledgeServer(Plugin[KnowledgeServerConfig]):
    """Firebox plugin providing a deployment's `KnowledgeService`, `Identity`, and `Gate`.

    Sharing these instances ensures every plugin in the deployment authenticates
    callers with the same principals and signing secret and checks permissions
    against the same gate.
    """

    provides = (KnowledgeService, Identity, Gate)

    async def mount(self, ctx: Context) -> None:
        service = await ctx.enter(KnowledgeService.open(ctx.root / self.config.directory))
        ctx.provide(KnowledgeService, service)
        ctx.provide(Identity, service.identity)
        ctx.provide(Gate, service.gate)
