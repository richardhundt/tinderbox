"""Firebox plugin that runs the bridge inside a deployment.

Example plugin configuration::

    - id: bridge
      name: bridge
      config:
        as: bridge                       # role identity used to write through the gate
        facts:
          Refund:
            RequestReturn:
              - entity: Return
                id: returnId
                set: {order: orderId, item: item, reason: reason}

Requires ``Log``, ``Runtime`` (for protocol definitions), and ``KnowledgeService``.
Attaches the bridge to the runtime as a log consumer under the plugin entry's id
so operators can inspect its position and trigger retry or rewind
(``OperatorClient.consumers``, ``GET /consumers``).

Writes go through the knowledge service gate under the configured role. The
operator must grant that role the scopes required by its facts along with
``knowledge.marks:read`` and ``knowledge.marks:write``. If any required scope is
missing, or if the declared facts do not match the protocols or ontology, mounting
fails before startup completes.
"""

from __future__ import annotations

from typing import Any

from charter.model.protocol import Protocol
from pydantic import Field

from tinderbox.bridge.bridge import MARK, Bridge
from tinderbox.bridge.facts import EntityFact, Facts
from tinderbox.gate import READ, WRITE
from firebox import Context, Plugin, PluginConfig
from tinderbox.knowledge import AuthorityTier, Knowledge
from tinderbox.log import Log
from tinderbox.runtime import Runtime
from tinderbox.service import GOLD, MARKS, SILVER, GatedKnowledge, KnowledgeService


class GatedBridge(Bridge):
    """``Bridge`` that writes through a ``KnowledgeService`` gate as a configured role.

    Re-fetches the role's active scopes on each batch so revoked grants take
    effect starting with the next batch.
    """

    def __init__(self, log: Log, service: KnowledgeService, role: str, protocols: list[Protocol], facts: Facts, **more: Any) -> None:
        super().__init__(log, service.knowledge, protocols, facts, actor=more.pop("actor", role), **more)
        self.service = service
        self.role = role

    async def get_knowledge(self) -> Knowledge:
        return await self.service.for_role(self.role)

    async def check(self) -> None:
        """Validate facts against protocols/ontology and verify all required role scopes.

        Checks ``knowledge.marks:read``, ``knowledge.marks:write``, write access on
        every mutated entity type, read access on link target types, and
        ``knowledge.silver:write`` / ``knowledge.gold:write`` for any fact resolving
        to Silver or Gold.

        Raises:
            InvalidFactsError: If the facts do not match the protocols or ontology.
            PermissionDeniedError: If the role lacks any required scope.
        """
        await super().check()
        view = GatedKnowledge(self.service.knowledge, await self.service.scopes(self.role))
        view.require(READ, MARKS)
        view.require(WRITE, MARKS)
        ontology = self.service.knowledge.ontology
        for by_message in self.facts.by_protocol.values():
            for facts in by_message.values():
                for fact in facts:
                    if isinstance(fact, EntityFact):
                        view.require(WRITE, fact.entity)
                        tier = self.facts.resolved_tier(fact, ontology, default_tier=self.default_tier)
                        if tier == "gold":
                            view.require(WRITE, GOLD)
                        elif tier == "silver" and not view.scopes.allows(WRITE, GOLD):
                            view.require(WRITE, SILVER)
                    else:
                        (source, _), (target, _) = fact.ends()
                        view.require(WRITE, source)
                        view.require(READ, target)


class BridgeConfig(PluginConfig):
    """Configuration for ``BridgePlugin``."""

    role: str = Field("bridge", alias="as")
    """Role identity used to write through the gate (YAML alias ``as``; need not be a protocol role; operator grants its scopes)."""
    facts: dict[str, dict[str, list[dict[str, Any]]]]
    """Message-to-fact declarations keyed by protocol name and message name (``tinderbox.bridge.Facts``)."""
    mark: str = MARK
    """Mark name storing the bridge's log position in the knowledge base."""
    default_tier: AuthorityTier | None = None
    """Optional global medallion tier override for all facts projected by this bridge (e.g. ``gold`` or ``silver``)."""


class BridgePlugin(Plugin[BridgeConfig]):
    """Tails the deployment log and projects message facts into the knowledge base.

    Provides ``Bridge`` and registers it on ``Runtime`` as a log consumer so
    operators can inspect and control its position.

    Subclass hooks:
        bridge: Construct the ``Bridge`` instance (e.g., to substitute a ``Bridge``
            subclass overriding ``changes``).
    """

    needs = (Log, Runtime, KnowledgeService)
    provides = (Bridge,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        bridge = self.bridge(ctx.get(Log), ctx.get(KnowledgeService), list(runtime.all_protocols().values()))
        await bridge.check()
        ctx.provide(Bridge, bridge)
        # Register as a runtime log consumer under this plugin entry's ID for operator visibility.
        await ctx.enter(runtime.attach(ctx.id, bridge))
        ctx.spawn(bridge.run, stop=bridge.stop)

    def bridge(self, log: Log, service: KnowledgeService, protocols: list[Protocol]) -> Bridge:
        """Construct the ``Bridge`` instance for this deployment."""
        return GatedBridge(
            log,
            service,
            self.config.role,
            protocols,
            Facts.from_mapping(self.config.facts),
            name=self.config.mark,
            default_tier=self.config.default_tier,
        )
