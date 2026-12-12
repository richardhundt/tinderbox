"""Inline and durable-stream Bronze -> Silver promotion runners.

- ``evaluate_and_apply`` runs any ``PromotionClassifier`` synchronously/inline on
  one entity reference (e.g. from an ingestion pipeline or tool handler).
- ``Promoter`` tails ``entity_versions.seq`` for configured entity types (persisting
  its durable cursor in ``marks``, mirroring ``tinderbox.bridge.Bridge``), evaluates
  each new active Bronze record, and applies its verdict through ``Knowledge``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from tinderbox.knowledge import EntityVersion, Grounding, Knowledge, NotFoundError, Ref
from tinderbox.promotion.classifiers import PromotionClassifier, PromotionDecision

logger = logging.getLogger(__name__)

MARK = "promoter"
"""Default mark name storing the promoter's ``entity_versions.seq`` cursor."""

IDLE = 0.5
"""Seconds to sleep when caught up to ``entity_versions``."""

EscalateHook = Callable[[EntityVersion, PromotionDecision], Awaitable[None] | None]


async def evaluate_and_apply(
    knowledge: Knowledge,
    ref: Ref,
    classifier: PromotionClassifier,
    *,
    actor: str,
    signals: Mapping[str, Any] | None = None,
    on_escalate: EscalateHook | None = None,
) -> tuple[PromotionDecision, EntityVersion]:
    """Evaluate *ref* with *classifier* and apply its verdict to *knowledge*.

    Returns ``(decision, resulting_version)``. On ``keep_bronze`` or ``escalate``,
    the entity remains active Bronze in storage; on ``escalate``, *on_escalate* is
    invoked if supplied.
    """
    version = await knowledge.at(ref.type, ref.id)
    decision = await classifier.evaluate(version, knowledge, signals=signals)

    if decision.action == "promote":
        grounding = decision.grounding
        if grounding is None and decision.reason:
            grounding = Grounding(scheme="promoter", summary=decision.reason, verifier=actor)
        elif grounding is not None and grounding.verifier is None:
            grounding = grounding.model_copy(update={"verifier": actor})
        updated = await knowledge.promote(
            ref.type,
            ref.id,
            tier=decision.target_tier,
            actor=actor,
            grounding=grounding,
            ttl=decision.ttl,
        )
        return decision, updated

    if decision.action == "revoke":
        revoked = await knowledge.revoke(
            ref.type,
            ref.id,
            actor=actor,
            reason=decision.reason or "revoked by promoter",
        )
        return decision, revoked

    if decision.action == "escalate" and on_escalate is not None:
        outcome = on_escalate(version, decision)
        if inspect.isawaitable(outcome):
            await outcome

    return decision, version


class Promoter:
    """Durable consumer tailing ``entity_versions.seq`` for Bronze records to classify and promote.

    Args:
        knowledge: Target knowledge base.
        types: Entity type labels to watch.
        classifier: ``PromotionClassifier`` evaluating each candidate Bronze record.
        actor: Actor identity stamped on ``promote`` / ``revoke`` history entries.
        name: Mark name storing the durable ``seq`` cursor.
        idle: Poll interval in seconds when caught up.
        batch: Maximum ``entity_versions`` rows processed per step.
    """

    def __init__(
        self,
        knowledge: Knowledge,
        types: Sequence[str],
        classifier: PromotionClassifier,
        *,
        actor: str = "promoter",
        name: str = MARK,
        idle: float = IDLE,
        batch: int = 100,
    ) -> None:
        self.knowledge = knowledge
        self.types = list(types)
        self.classifier = classifier
        self.actor = actor
        self.name = name
        self.idle = idle
        self.batch = batch
        self._stopping = False
        self._lock = asyncio.Lock()

    async def get_knowledge(self) -> Knowledge:
        """Subclass hook returning the ``Knowledge`` view for the current batch."""
        return self.knowledge

    async def on_escalate(self, version: EntityVersion, decision: PromotionDecision) -> None:
        """Subclass hook called when a classifier votes ``escalate``.

        Default logs a warning; override to enqueue human review, trigger a
        frontier verifier model, or open a Charter review enactment.
        """
        logger.warning(
            "ESCALATED %s '%s' (v%s): %s",
            version.type,
            version.id,
            version.version,
            decision.reason,
        )

    async def cursor(self) -> int:
        """Return the last processed ``entity_versions.seq`` persisted in ``marks``."""
        doc = await (await self.get_knowledge()).mark(self.name)
        if isinstance(doc, Mapping) and isinstance(doc.get("seq"), int):
            return int(doc["seq"])
        return 0

    async def _save_cursor(self, kb: Knowledge, seq: int) -> None:
        await kb.apply([], mark=(self.name, {"seq": seq}))

    async def rewind(self, seq: int = 0) -> None:
        """Reset the durable ``entity_versions.seq`` cursor so Bronze records after *seq* are re-evaluated."""
        if seq < 0:
            raise ValueError("seq must be >= 0")
        async with self._lock:
            kb = await self.get_knowledge()
            await self._save_cursor(kb, seq)

    async def step(self) -> list[tuple[Ref, PromotionDecision]]:
        """Process up to ``self.batch`` new Bronze history rows and advance the durable mark."""
        async with self._lock:
            kb = await self.get_knowledge()
            after = await self.cursor()
            rows = await kb.history_since(
                after,
                types=self.types,
                tier="bronze",
                status="active",
                limit=self.batch,
            )
            if not rows:
                return []

            outcomes: list[tuple[Ref, PromotionDecision]] = []
            seen_latest: set[Ref] = set()
            last_seq = after
            for row in rows:
                if row.seq is not None and row.seq > last_seq:
                    last_seq = row.seq
                if row.ref in seen_latest:
                    continue
                seen_latest.add(row.ref)
                # Confirm the entity is STILL active Bronze at its latest version (safe on rewind/dedup).
                try:
                    latest = await kb.at(row.type, row.id)
                except NotFoundError:
                    continue
                if latest.tier != "bronze" or latest.status != "active":
                    continue
                decision, _ = await evaluate_and_apply(
                    kb,
                    row.ref,
                    self.classifier,
                    actor=self.actor,
                    on_escalate=self.on_escalate,
                )
                outcomes.append((row.ref, decision))

            await self._save_cursor(kb, last_seq)
            return outcomes

    async def run(self) -> None:
        """Tail ``entity_versions`` until ``stop()`` is requested."""
        try:
            while not self._stopping:
                processed = await self.step()
                if not processed:
                    await asyncio.sleep(self.idle)
        finally:
            self._stopping = False

    def stop(self) -> None:
        """Request graceful stop once the current step finishes."""
        self._stopping = True
