"""Pluggable Bronze -> Silver promotion classifiers and logit-calibration helpers.

A ``PromotionClassifier`` evaluates a candidate Bronze ``EntityVersion`` (with
optional out-of-band signals such as VLM token logprobs or System-1 decision
outputs) and returns a ``PromotionDecision``:

- ``promote``: lift the entity to ``target_tier`` (default ``silver``) with
  structured ``Grounding`` and optional TTL.
- ``keep_bronze``: leave the entity at ephemeral Bronze.
- ``escalate``: leave the entity at ephemeral Bronze and notify the promoter's
  ``on_escalate`` workflow hook (human review, frontier model, or Charter protocol).
- ``revoke``: retract the entity immediately in valid time.

Built-in classifiers compose via ``AllOfPromoter`` / ``AnyOfPromoter`` and can be
constructed declaratively from YAML via ``build_classifier``.
"""

from __future__ import annotations

import inspect
import math
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from tinderbox.knowledge import (
    DEFAULT_SILVER_TTL,
    AuthorityTier,
    EntityVersion,
    Grounding,
    Knowledge,
    Ref,
    parse_duration,
)

PromotionAction = Literal["promote", "keep_bronze", "escalate", "revoke"]
"""Verdict emitted by a ``PromotionClassifier``."""


class PromotionDecision(BaseModel):
    """Structured outcome returned by a ``PromotionClassifier``."""

    model_config = ConfigDict(extra="forbid")

    action: PromotionAction
    target_tier: AuthorityTier = "silver"
    ttl: timedelta | None = DEFAULT_SILVER_TTL
    grounding: Grounding | None = None
    reason: str = ""


class PromotionClassifier(Protocol):
    """Async interface implemented by all pluggable Bronze -> Silver classifiers."""

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision: ...


# -- Logit-calibration helpers for LLM / VLM self-reported confidence ------------------


def logit_calibrated_score(stated_score: float, max_score: float, token_logprob: float) -> float:
    """Calibrate a model's self-reported score (e.g. ``4`` out of ``5``) by the
    probability mass on the emitted confidence token (``exp(token_logprob)``).

    If a model reports ``4 / 5`` (0.80) but assigned only ``0.35`` probability to
    the token ``"4"``, the calibrated score drops to ``0.28``.
    """
    if max_score <= 0:
        raise ValueError("max_score must be positive")
    if token_logprob > 0:
        raise ValueError("token_logprob must be <= 0.0 (natural log probability)")
    normalized = max(0.0, min(1.0, stated_score / max_score))
    prob = min(1.0, math.exp(token_logprob))
    return normalized * prob


def expected_distribution_score(token_logprobs: Mapping[float, float], *, max_score: float = 1.0) -> float:
    """Compute the normalized expected score from a token logprob distribution over
    numeric rating tokens (e.g. ``{1: -3.2, 2: -2.1, 3: -1.4, 4: -0.6, 5: -1.9}``).
    """
    if not token_logprobs:
        raise ValueError("token_logprobs cannot be empty")
    if max_score <= 0:
        raise ValueError("max_score must be positive")
    top = max(token_logprobs.values())
    weights = {score: math.exp(lp - top) for score, lp in token_logprobs.items()}
    total = sum(weights.values())
    if total <= 0:
        return 0.0
    expected = sum(score * w for score, w in weights.items()) / total
    return max(0.0, min(1.0, expected / max_score))


# -- Built-in classifiers --------------------------------------------------------------


class AutoPromoter:
    """Always promotes matching Bronze records (useful for trusted pipelines or flat KBs)."""

    def __init__(
        self,
        *,
        target_tier: AuthorityTier = "silver",
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        scheme: str = "auto",
        reason: str = "auto-promoted",
    ) -> None:
        self.target_tier: AuthorityTier = target_tier
        self.ttl = ttl
        self.scheme = scheme
        self.reason = reason

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        return PromotionDecision(
            action="promote",
            target_tier=self.target_tier,
            ttl=None if self.target_tier == "gold" else self.ttl,
            grounding=Grounding(scheme=self.scheme, summary=self.reason),
            reason=self.reason,
        )


class ConfidencePromoter:
    """Three-band confidence gate (works with calibrated VLM logprobs or System-1 scores).

    Score lookup precedence:
    1. ``signals[score_field]`` (out-of-band signal supplied at evaluation time)
    2. ``version.grounding_detail.score`` (when structured grounding is attached)
    3. ``version.grounding_detail.metadata[score_field]``
    4. ``version.properties[score_field]``
    """

    def __init__(
        self,
        *,
        min_promote: float = 0.85,
        min_escalate: float | None = None,
        score_field: str = "confidence",
        target_tier: AuthorityTier = "silver",
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        scheme: str = "confidence",
    ) -> None:
        if min_escalate is not None and min_escalate > min_promote:
            raise ValueError("min_escalate must be <= min_promote")
        self.min_promote = float(min_promote)
        self.min_escalate = None if min_escalate is None else float(min_escalate)
        self.score_field = score_field
        self.target_tier: AuthorityTier = target_tier
        self.ttl = ttl
        self.scheme = scheme

    def _extract_score(self, version: EntityVersion, signals: Mapping[str, Any] | None) -> float | None:
        candidates: list[Any] = []
        if signals and self.score_field in signals:
            candidates.append(signals[self.score_field])
        if version.grounding_detail is not None:
            if version.grounding_detail.score is not None:
                candidates.append(version.grounding_detail.score)
            if self.score_field in version.grounding_detail.metadata:
                candidates.append(version.grounding_detail.metadata[self.score_field])
        if version.properties and self.score_field in version.properties:
            candidates.append(version.properties[self.score_field])
        for raw in candidates:
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
                return float(raw)
        return None

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        score = self._extract_score(version, signals)
        if score is None:
            return PromotionDecision(
                action="keep_bronze",
                reason=f"missing numeric confidence field '{self.score_field}'",
            )
        extra_meta = dict(version.grounding_detail.metadata) if version.grounding_detail else {}
        if signals:
            for k, v in signals.items():
                if isinstance(v, (str, int, float, bool)) or v is None:
                    extra_meta[k] = v
        refs = list(version.grounding_detail.refs) if version.grounding_detail else []

        if score >= self.min_promote:
            summary = f"{self.scheme}:{self.score_field}={score:.3f} >= {self.min_promote:.3f}"
            return PromotionDecision(
                action="promote",
                target_tier=self.target_tier,
                ttl=None if self.target_tier == "gold" else self.ttl,
                grounding=Grounding(scheme=self.scheme, summary=summary, score=score, refs=refs, metadata=extra_meta),
                reason=summary,
            )
        if self.min_escalate is not None and score >= self.min_escalate:
            summary = f"escalated:{self.score_field}={score:.3f} in [{self.min_escalate:.3f}, {self.min_promote:.3f})"
            return PromotionDecision(
                action="escalate",
                grounding=Grounding(scheme=self.scheme, summary=summary, score=score, refs=refs, metadata=extra_meta),
                reason=summary,
            )
        return PromotionDecision(
            action="keep_bronze",
            grounding=Grounding(scheme=self.scheme, summary=f"below_threshold:{score:.3f}", score=score, refs=refs, metadata=extra_meta),
            reason=f"{self.score_field}={score:.3f} < {self.min_promote:.3f}",
        )


class CorroborationPromoter:
    """Requires >= ``min_sources`` distinct corroborating sources (preventing single-agent self-promotion).

    Counts distinct corroborators from:
    - ``signals["refs"]`` or ``version.grounding_detail.refs`` (verified ``Ref`` pointers), and/or
    - distinct ``authored_by`` principals across the entity's ``history()`` when ``distinct_authors=True``.
    """

    def __init__(
        self,
        *,
        min_sources: int = 2,
        distinct_authors: bool = True,
        target_tier: AuthorityTier = "silver",
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        scheme: str = "corroboration",
    ) -> None:
        if min_sources < 1:
            raise ValueError("min_sources must be >= 1")
        self.min_sources = min_sources
        self.distinct_authors = distinct_authors
        self.target_tier: AuthorityTier = target_tier
        self.ttl = ttl
        self.scheme = scheme

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        refs: list[Ref] = []
        if version.grounding_detail is not None:
            refs.extend(version.grounding_detail.refs)
        if signals and isinstance(signals.get("refs"), Sequence):
            for item in signals["refs"]:
                refs.append(item if isinstance(item, Ref) else Ref.model_validate(item))
        unique_refs = list(dict.fromkeys(refs))

        hist = await knowledge.history(version.type, version.id)
        authors = {v.authored_by for v in hist if v.authored_by and v.op != "delete"}
        if signals and isinstance(signals.get("authors"), Sequence):
            authors.update(str(a) for a in signals["authors"] if a)

        if self.distinct_authors:
            count = len(authors)
        else:
            count = max(len(unique_refs), len(authors))

        if count >= self.min_sources:
            summary = f"corroborated:{count}/{self.min_sources} sources"
            return PromotionDecision(
                action="promote",
                target_tier=self.target_tier,
                ttl=None if self.target_tier == "gold" else self.ttl,
                grounding=Grounding(
                    scheme=self.scheme,
                    summary=summary,
                    score=float(count),
                    refs=unique_refs,
                    metadata={"authors": sorted(authors), "source_count": count},
                ),
                reason=summary,
            )
        return PromotionDecision(
            action="keep_bronze",
            reason=f"only {count}/{self.min_sources} distinct corroborating sources",
        )


class WitnessPromoter:
    """Verifies that a linked witness entity exists in the KB (and optionally matches an expected property)."""

    def __init__(
        self,
        *,
        link_type: str,
        target_property: str | None = None,
        expected_value: Any = None,
        incoming: bool = False,
        target_tier: AuthorityTier = "silver",
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        scheme: str = "witness",
    ) -> None:
        self.link_type = link_type
        self.target_property = target_property
        self.expected_value = expected_value
        self.incoming = incoming
        self.target_tier: AuthorityTier = target_tier
        self.ttl = ttl
        self.scheme = scheme

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        neighbours = await knowledge.neighbours(version.ref, self.link_type, incoming=self.incoming)
        matched: list[Ref] = []
        for entity in neighbours:
            if self.target_property is None or entity.properties.get(self.target_property) == self.expected_value:
                matched.append(entity.ref)
        if matched:
            refs_str = ", ".join(f"{r.type}:{r.id}" for r in matched[:5])
            summary = f"witness:{self.link_type}({refs_str})"
            return PromotionDecision(
                action="promote",
                target_tier=self.target_tier,
                ttl=None if self.target_tier == "gold" else self.ttl,
                grounding=Grounding(scheme=self.scheme, summary=summary, refs=matched),
                reason=summary,
            )
        detail = f" with {self.target_property}={self.expected_value!r}" if self.target_property else ""
        return PromotionDecision(
            action="keep_bronze",
            reason=f"no linked '{self.link_type}' witness found{detail}",
        )


ROIEvaluator = Callable[
    [EntityVersion, Knowledge, Mapping[str, Any] | None],
    tuple[int, float, float, str] | Awaitable[tuple[int, float, float, str]],
]
"""Callback returning ``(incidents, benefit, cost, summary)`` for ``ROIPromoter``."""


class ROIPromoter:
    """Zero-parameter observable cost-benefit gate (``incidents >= min_incidents`` and ``benefit - cost > min_net_saved``)."""

    def __init__(
        self,
        evaluate_roi: ROIEvaluator,
        *,
        min_incidents: int = 2,
        min_net_saved: float = 0.0,
        target_tier: AuthorityTier = "silver",
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        scheme: str = "roi",
    ) -> None:
        self.evaluate_roi = evaluate_roi
        self.min_incidents = min_incidents
        self.min_net_saved = min_net_saved
        self.target_tier: AuthorityTier = target_tier
        self.ttl = ttl
        self.scheme = scheme

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        raw = self.evaluate_roi(version, knowledge, signals)
        incidents, benefit, cost, note = await raw if inspect.isawaitable(raw) else raw
        net = float(benefit) - float(cost)
        refs = list(version.grounding_detail.refs) if version.grounding_detail else []
        meta = {"incidents": incidents, "benefit": benefit, "cost": cost, "net_saved": net}
        if incidents >= self.min_incidents and net > self.min_net_saved:
            summary = f"{note} (ROI={net:+.2f})" if note else f"ROI={net:+.2f} ({incidents} incidents)"
            return PromotionDecision(
                action="promote",
                target_tier=self.target_tier,
                ttl=None if self.target_tier == "gold" else self.ttl,
                grounding=Grounding(scheme=self.scheme, summary=summary, score=net, refs=refs, metadata=meta),
                reason=summary,
            )
        reason = f"ROI gate refused: incidents={incidents}/{self.min_incidents}, net={net:+.2f} <= {self.min_net_saved:+.2f}"
        if note:
            reason = f"{reason} ({note})"
        return PromotionDecision(
            action="keep_bronze",
            grounding=Grounding(scheme=self.scheme, summary=reason, score=net, refs=refs, metadata=meta),
            reason=reason,
        )


class AllOfPromoter:
    """Requires every child classifier to vote ``promote`` (merges refs & summaries)."""

    def __init__(
        self,
        classifiers: Sequence[PromotionClassifier],
        *,
        target_tier: AuthorityTier = "silver",
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
    ) -> None:
        if not classifiers:
            raise ValueError("AllOfPromoter requires at least one classifier")
        self.classifiers = list(classifiers)
        self.target_tier: AuthorityTier = target_tier
        self.ttl = ttl

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        decisions = [await clf.evaluate(version, knowledge, signals=signals) for clf in self.classifiers]
        for action in ("revoke", "keep_bronze", "escalate"):
            for d in decisions:
                if d.action == action:
                    return d
        refs: list[Ref] = []
        summaries: list[str] = []
        meta: dict[str, Any] = {}
        for d in decisions:
            if d.grounding is not None:
                refs.extend(d.grounding.refs)
                summaries.append(d.grounding.summary)
                meta.update(d.grounding.metadata)
            elif d.reason:
                summaries.append(d.reason)
        unique_refs = list(dict.fromkeys(refs))
        combined = "; ".join(summaries) or "all_of passed"
        return PromotionDecision(
            action="promote",
            target_tier=self.target_tier,
            ttl=None if self.target_tier == "gold" else self.ttl,
            grounding=Grounding(scheme="all_of", summary=combined, refs=unique_refs, metadata=meta),
            reason=combined,
        )


class AnyOfPromoter:
    """Promotes as soon as any child classifier votes ``promote`` (falls back to ``escalate`` then ``keep_bronze``)."""

    def __init__(self, classifiers: Sequence[PromotionClassifier]) -> None:
        if not classifiers:
            raise ValueError("AnyOfPromoter requires at least one classifier")
        self.classifiers = list(classifiers)

    async def evaluate(
        self,
        version: EntityVersion,
        knowledge: Knowledge,
        *,
        signals: Mapping[str, Any] | None = None,
    ) -> PromotionDecision:
        decisions = [await clf.evaluate(version, knowledge, signals=signals) for clf in self.classifiers]
        for d in decisions:
            if d.action == "promote":
                return d
        for d in decisions:
            if d.action == "escalate":
                return d
        for d in decisions:
            if d.action == "revoke":
                return d
        reasons = "; ".join(d.reason for d in decisions if d.reason) or "no classifier approved promotion"
        return PromotionDecision(action="keep_bronze", reason=reasons)


def _ttl_arg(spec: Mapping[str, Any]) -> timedelta | None:
    if "ttl" not in spec:
        return DEFAULT_SILVER_TTL
    return parse_duration(spec["ttl"])


def build_classifier(spec: Mapping[str, Any]) -> PromotionClassifier:
    """Construct a built-in ``PromotionClassifier`` from a declarative YAML/JSON mapping."""
    kind = str(spec.get("kind") or "").strip().lower()
    target_tier: AuthorityTier = spec.get("target_tier", "silver")
    ttl = _ttl_arg(spec)

    if kind == "auto":
        return AutoPromoter(target_tier=target_tier, ttl=ttl, reason=str(spec.get("reason") or "auto-promoted"))
    if kind == "confidence":
        return ConfidencePromoter(
            min_promote=float(spec.get("min_promote", 0.85)),
            min_escalate=None if spec.get("min_escalate") is None else float(spec["min_escalate"]),
            score_field=str(spec.get("score_field") or "confidence"),
            target_tier=target_tier,
            ttl=ttl,
        )
    if kind == "corroboration":
        return CorroborationPromoter(
            min_sources=int(spec.get("min_sources", 2)),
            distinct_authors=bool(spec.get("distinct_authors", True)),
            target_tier=target_tier,
            ttl=ttl,
        )
    if kind == "witness":
        if not spec.get("link_type"):
            raise ValueError("witness classifier requires 'link_type'")
        return WitnessPromoter(
            link_type=str(spec["link_type"]),
            target_property=spec.get("target_property"),
            expected_value=spec.get("expected_value"),
            incoming=bool(spec.get("incoming", False)),
            target_tier=target_tier,
            ttl=ttl,
        )
    if kind == "all_of":
        children = [build_classifier(child) for child in spec.get("rules", ())]
        return AllOfPromoter(children, target_tier=target_tier, ttl=ttl)
    if kind == "any_of":
        children = [build_classifier(child) for child in spec.get("rules", ())]
        return AnyOfPromoter(children)
    raise ValueError(f"unknown promotion classifier kind {kind!r}; valid: auto, confidence, corroboration, witness, all_of, any_of")
