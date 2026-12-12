"""Pluggable Bronze -> Silver medallion promotion surface.

Provides:
- ``PromotionClassifier`` protocol and composable built-ins (``AutoPromoter``,
  ``ConfidencePromoter``, ``CorroborationPromoter``, ``WitnessPromoter``,
  ``ROIPromoter``, ``AllOfPromoter``, ``AnyOfPromoter``), plus logit-calibration
  helpers (``logit_calibrated_score``, ``expected_distribution_score``).
- Inline helper ``evaluate_and_apply`` for synchronous ingestion pipelines and tools.
- Durable ``Promoter`` consumer + Firebox ``PromoterPlugin`` tailing
  ``entity_versions.seq`` with a persisted mark cursor and gated ``knowledge.silver:write``.
"""

from tinderbox.promotion.classifiers import (
    AllOfPromoter,
    AnyOfPromoter,
    AutoPromoter,
    ConfidencePromoter,
    CorroborationPromoter,
    PromotionAction,
    PromotionClassifier,
    PromotionDecision,
    ROIEvaluator,
    ROIPromoter,
    WitnessPromoter,
    build_classifier,
    expected_distribution_score,
    logit_calibrated_score,
)
from tinderbox.promotion.plugin import GatedPromoter, PromoterConfig, PromoterPlugin
from tinderbox.promotion.promoter import IDLE, MARK, EscalateHook, Promoter, evaluate_and_apply

__all__ = [
    "AllOfPromoter",
    "AnyOfPromoter",
    "AutoPromoter",
    "ConfidencePromoter",
    "CorroborationPromoter",
    "EscalateHook",
    "GatedPromoter",
    "IDLE",
    "MARK",
    "Promoter",
    "PromoterConfig",
    "PromoterPlugin",
    "PromotionAction",
    "PromotionClassifier",
    "PromotionDecision",
    "ROIEvaluator",
    "ROIPromoter",
    "WitnessPromoter",
    "build_classifier",
    "evaluate_and_apply",
    "expected_distribution_score",
    "logit_calibrated_score",
]
