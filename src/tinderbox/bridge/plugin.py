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

It needs the log, the runtime, whose protocols it reads, and the knowledge
service.  It is attached to the runtime as a consumer of the log, by the
id of its entry: an operator sees how far it has come, and has it retry
and rewind (``Operating.consumers``, ``GET /consumers``).  It writes through the gate, as the role that its entry names:
the operator grants that role the scopes that its facts take, and
``knowledge.marks:read`` and ``knowledge.marks:write``.  A role that lacks one is the
service's refusal when the plugin is mounted, and nothing starts; so are
facts that do not fit the protocols or the ontology.
"""

from __future__ import annotations

from typing import Any

from flint.model.protocol import Protocol
from pydantic import Field

from tinderbox.bridge.bridge import MARK, Bridge
from tinderbox.bridge.facts import EntityFact, Facts
from tinderbox.gate import READ, WRITE
from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.knowledge import Knowledge
from tinderbox.log import Log
from tinderbox.runtime import Runtime
from tinderbox.service import MARKS, GatedKnowledge, KnowledgeService


class GatedBridge(Bridge):
    """A bridge that writes through the gate of a knowledge service, as a
    role.  The scopes of the role are asked for each batch, so a grant
    that is taken is gone from the next."""

    def __init__(self, log: Log, service: KnowledgeService, role: str, protocols: list[Protocol], facts: Facts, **more: Any) -> None:
        super().__init__(log, service.knowledge, protocols, facts, **more)
        self.service = service
        self.role = role

    async def seen(self) -> Knowledge:
        return await self.service.seen(self.role)

    async def check(self) -> None:
        """The facts fit, and the role may write each of them and keep
        its mark: else the service's ``Refused``."""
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
    """The role that the bridge writes as.  It need be no role of a
    protocol; the operator grants it its scopes."""
    facts: dict[str, dict[str, list[dict[str, Any]]]]
    """For a protocol, by its name, and a message of it: the facts that
    the message makes (``tinderbox.bridge.Facts``)."""
    mark: str = MARK
    """The name of its mark in the knowledge base."""


class BridgePlugin(Plugin[BridgeConfig]):
    """Follows the log of the deployment and writes the facts of its
    messages to the knowledge base.  It provides the ``Bridge``, and
    attaches it to the runtime as a consumer of the log, for an operator
    who asks how far it has come.

    A subclass can change a step: ``bridge`` makes the bridge, which may
    be a subclass of ``Bridge`` with another ``changes``.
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
        """The bridge of this deployment."""
        return GatedBridge(log, service, self.config.role, protocols, Facts.of(self.config.facts), name=self.config.mark)
