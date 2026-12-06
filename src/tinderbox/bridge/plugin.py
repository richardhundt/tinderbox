"""The bridge as a plugin.

    - id: bridge
      name: bridge
      config:
        as: bridge                       # the role that it writes as
        facts:
          Refund:
            RequestReturn:
              - entity: Return
                id: returnId
                set: {order: orderId, item: item, reason: reason}

The plugin needs the log, the runtime, whose protocols it reads, and the
knowledge service.  The plugin attaches the bridge to the runtime as a
consumer of the log, under the id of its entry.  An operator can then see
the bridge's position, and can make the bridge retry and rewind
(``Operating.consumers``, ``GET /consumers``).

The bridge writes through the gate, as the role that its entry names.  The
operator must grant that role the scopes that its facts need, and
``knowledge.marks:read`` and ``knowledge.marks:write``.  When the role
lacks one of these scopes, the service refuses while the plugin is
mounted, and nothing starts.  The same happens when the facts do not fit
the protocols or the ontology.
"""

from __future__ import annotations

from typing import Any

from flint.model.protocol import Protocol
from pydantic import Field

from tinderbox.bridge.bridge import MARK, Bridge
from tinderbox.bridge.facts import EntityFact, Facts
from tinderbox.gate import READ, WRITE
from firebox import Context, Plugin, PluginConfig
from tinderbox.knowledge import Knowledge
from tinderbox.log import Log
from tinderbox.runtime import Runtime
from tinderbox.service import MARKS, GatedKnowledge, KnowledgeService


class GatedBridge(Bridge):
    """A bridge that writes through the gate of a knowledge service, as a
    role.  The bridge reads the role's scopes for each batch, so a revoked
    grant no longer applies from the next batch on."""

    def __init__(self, log: Log, service: KnowledgeService, role: str, protocols: list[Protocol], facts: Facts, **more: Any) -> None:
        super().__init__(log, service.knowledge, protocols, facts, **more)
        self.service = service
        self.role = role

    async def seen(self) -> Knowledge:
        return await self.service.seen(self.role)

    async def check(self) -> None:
        """Check that the facts fit, and that the role may write each fact
        and keep the bridge's mark.  Raise the service's ``Refused``
        otherwise."""
        await super().check()
        view = GatedKnowledge(self.service.knowledge, await self.service.scopes(self.role))
        view.need(READ, MARKS)
        view.need(WRITE, MARKS)
        for by_message in self.facts.by_protocol.values():
            for facts in by_message.values():
                for fact in facts:
                    if isinstance(fact, EntityFact):
                        view.need(WRITE, fact.entity)
                    else:
                        (source, _), (target, _) = fact.ends()
                        view.need(WRITE, source)
                        view.need(READ, target)


class BridgeConfig(PluginConfig):
    role: str = Field("bridge", alias="as")
    """The role that the bridge writes as.  It does not need to be a role of
    a protocol.  The operator grants the role its scopes."""
    facts: dict[str, dict[str, list[dict[str, Any]]]]
    """The facts that each message makes, by protocol name and by message
    name (``tinderbox.bridge.Facts``)."""
    mark: str = MARK
    """The name of the bridge's mark in the knowledge base."""


class BridgePlugin(Plugin[BridgeConfig]):
    """Follows the deployment's log and writes the facts of its messages to
    the knowledge base.  The plugin provides the ``Bridge``, and attaches
    it to the runtime as a consumer of the log, so that an operator can ask
    for the bridge's position.

    A subclass can override a step: ``bridge`` creates the bridge, which
    can be a subclass of ``Bridge`` that overrides ``changes``.
    """

    needs = (Log, Runtime, KnowledgeService)
    provides = (Bridge,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        bridge = self.bridge(ctx.get(Log), ctx.get(KnowledgeService), list(runtime.protocols.values()))
        await bridge.check()
        ctx.provide(Bridge, bridge)
        # An operator of the runtime sees how far the bridge has come, by the id of this entry.
        await ctx.enter(runtime.attach(ctx.id, bridge))
        ctx.spawn(bridge.run, stop=bridge.stop)

    def bridge(self, log: Log, service: KnowledgeService, protocols: list[Protocol]) -> Bridge:
        """Create the bridge of this deployment."""
        return GatedBridge(log, service, self.config.role, protocols, Facts.of(self.config.facts), name=self.config.mark)
