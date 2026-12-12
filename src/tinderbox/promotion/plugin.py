"""Firebox plugin ``promoter`` mounting a gated Bronze -> Silver ``Promoter`` consumer.

Example deployment configuration::

    - id: promote-conventions
      name: promoter
      config:
        as: promoter-conventions
        types: [Convention]
        classifier:
          kind: all_of
          rules:
            - {kind: corroboration, min_sources: 2, distinct_authors: true}
            - {kind: witness, link_type: grounded_by, target_property: outcome, expected_value: done}

Requires ``KnowledgeService``. Writes go through ``GatedKnowledge`` under the
configured role (``as``), which must hold ``knowledge.marks:read``,
``knowledge.marks:write``, ``<Type>:read`` & ``<Type>:write`` for every watched
type, and ``knowledge.silver:write`` (or ``knowledge.gold:write`` if promoting to
Gold). Mounting fails fast at startup if any scope or entity type is missing.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from firebox import Context, Plugin, PluginConfig
from pydantic import Field

from tinderbox.gate import READ, WRITE
from tinderbox.knowledge import Knowledge
from tinderbox.promotion.classifiers import PromotionClassifier, build_classifier
from tinderbox.promotion.promoter import IDLE, MARK, Promoter
from tinderbox.service import GOLD, MARKS, SILVER, GatedKnowledge, KnowledgeService


class GatedPromoter(Promoter):
    """``Promoter`` writing through ``KnowledgeService``'s gate as a configured role."""

    def __init__(
        self,
        service: KnowledgeService,
        role: str,
        types: Sequence[str],
        classifier: PromotionClassifier,
        *,
        name: str = MARK,
        idle: float = IDLE,
        batch: int = 100,
        requires_gold: bool = False,
    ) -> None:
        super().__init__(service.knowledge, types, classifier, actor=role, name=name, idle=idle, batch=batch)
        self.service = service
        self.role = role
        self.requires_gold = requires_gold

    async def get_knowledge(self) -> Knowledge:
        return await self.service.for_role(self.role)

    async def check(self) -> None:
        """Validate watched entity types against the ontology and verify all required gate scopes."""
        ontology = self.service.knowledge.ontology
        for label in self.types:
            ontology.entity_type(label)
        view = GatedKnowledge(self.service.knowledge, await self.service.scopes(self.role))
        view.require(READ, MARKS)
        view.require(WRITE, MARKS)
        for label in self.types:
            view.require(READ, label)
            view.require(WRITE, label)
        if self.requires_gold:
            view.require(WRITE, GOLD)
        elif not view.scopes.allows(WRITE, GOLD):
            view.require(WRITE, SILVER)


class PromoterConfig(PluginConfig):
    """Configuration for ``PromoterPlugin``."""

    role: str = Field("promoter", alias="as")
    """Role identity used to evaluate and promote through the gate."""
    types: list[str]
    """Entity type labels watched for new Bronze versions."""
    classifier: dict[str, Any] = Field(default_factory=lambda: {"kind": "auto"})
    """Declarative classifier configuration passed to ``build_classifier``."""
    mark: str | None = None
    """Optional durable mark name (defaults to ``'promoter:<plugin-id>'``)."""
    idle: float = IDLE
    """Poll wait interval in seconds when caught up."""
    batch: int = 100
    """Maximum ``entity_versions`` rows processed per step."""


class PromoterPlugin(Plugin[PromoterConfig]):
    """Firebox plugin that runs a gated ``Promoter`` over ``entity_versions``.

    Subclass hooks:
        build_classifier: Override to supply a custom Python/VLM/System-1 classifier.
        promoter: Override to customize ``Promoter`` instantiation (e.g. custom ``on_escalate``).
    """

    needs = (KnowledgeService,)
    provides = (Promoter,)

    async def mount(self, ctx: Context) -> None:
        service = ctx.get(KnowledgeService)
        mark_name = self.config.mark or f"{MARK}:{ctx.id}"
        instance = self.promoter(service, mark_name)
        await instance.check()
        ctx.provide(Promoter, instance)
        ctx.spawn(instance.run, stop=instance.stop)

    def build_classifier(self) -> PromotionClassifier:
        """Construct the ``PromotionClassifier`` from ``self.config.classifier``."""
        return build_classifier(self.config.classifier)

    def promoter(self, service: KnowledgeService, mark_name: str) -> GatedPromoter:
        """Construct the ``GatedPromoter`` instance for this deployment."""
        requires_gold = self.config.classifier.get("target_tier") == "gold"
        return GatedPromoter(
            service,
            self.config.role,
            self.config.types,
            self.build_classifier(),
            name=mark_name,
            idle=self.config.idle,
            batch=self.config.batch,
            requires_gold=requires_gold,
        )
