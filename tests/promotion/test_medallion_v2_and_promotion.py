"""Tests for Tinderbox v0.5.0: ontology extensions, structured Grounding,
safe-by-default KnowledgeTools, Bridge tier precedence, and pluggable promotion."""

from __future__ import annotations

import math
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from charter.ail.compiler import Compiler
from charter.ail.grammar import parse_charter
from pydantic import ValidationError
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from tinderbox.bridge import Bridge, Facts, GatedBridge
from tinderbox.gate import PermissionDeniedError
from tinderbox.host import FORM, SENT
from tinderbox.knowledge import (
    EntityVersion,
    Grounding,
    KnowledgeBase,
    Merge,
    Ontology,
    Put,
    Ref,
    SqliteStore,
    parse_duration,
)
from tinderbox.log import SqliteLog
from tinderbox.promotion import (
    AllOfPromoter,
    AnyOfPromoter,
    AutoPromoter,
    ConfidencePromoter,
    CorroborationPromoter,
    GatedPromoter,
    Promoter,
    ROIPromoter,
    WitnessPromoter,
    build_classifier,
    evaluate_and_apply,
    expected_distribution_score,
    logit_calibrated_score,
)
from tinderbox.service import KnowledgeService
from tinderbox.tools import KnowledgeTools

EXTENDED_ONTOLOGY: dict[str, Any] = {
    "entity_types": [
        {
            "label": "Task",
            "extensions": {
                "tinderbox": {"default_tier": "gold"},
                "kindling": {"operational": True},
            },
            "properties": [
                {"name": "task_id", "identity": True},
                {"name": "outcome"},
            ],
        },
        {
            "label": "Convention",
            "extensions": {
                "tinderbox": {
                    "default_tier": "bronze",
                    "bronze_ttl": "7d",
                    "silver_ttl": "14d",
                },
                "kindling": {"hydrate_min_tier": "silver"},
            },
            "properties": [
                {"name": "conv_id", "identity": True},
                {"name": "summary", "required": True},
                {
                    "name": "confidence",
                    "type": "float",
                    "extensions": {
                        "flint": {"matcher": {"comparator": "jaro_winkler", "m": 0.92, "u": 0.08}},
                    },
                },
            ],
        },
        {
            "label": "Claim",
            "extensions": {
                "tinderbox": {"default_tier": "bronze", "bronze_ttl": "3d"},
                "acme": {"owner": "claims-team"},
            },
            "properties": [
                {"name": "claim_id", "identity": True},
                {"name": "text", "required": True},
                {"name": "confidence", "type": "float"},
            ],
        },
    ],
    "relationships": [
        {"type": "grounded_by", "source": "Convention", "target": "Task"},
    ],
}


def test_ontology_extensions_validation_and_retuning_skips_refit(tmp_path: Path) -> None:
    """Namespaced extensions validate strictly, preserve third-party namespaces (like Fellegi-Sunter
    matchers), and retuning extensions in place does not rewrite entities."""
    ont = Ontology.model_validate(EXTENDED_ONTOLOGY)
    conv = ont.entity_type("Convention")
    assert conv.default_tier == "bronze"
    assert conv.bronze_ttl == timedelta(days=7)
    assert conv.silver_ttl == timedelta(days=14)
    assert conv.extensions["kindling"] == {"hydrate_min_tier": "silver"}
    conf_prop = conv.get_property("confidence")
    assert conf_prop is not None and conf_prop.extensions["flint"]["matcher"]["m"] == 0.92
    assert ont.entity_type("Task").default_tier == "gold"

    # Bad namespace key / bad value / bad tinderbox field / bad TTL are refused loudly
    for bad_ext in (
        {"BadCase": {}},
        {"acme": 123},
        {"tinderbox": {"unknown_key": 1}},
        {"tinderbox": {"bronze_ttl": "not-a-duration"}},
    ):
        with pytest.raises(ValidationError):
            Ontology.model_validate(
                {
                    "entity_types": [
                        {
                            "label": "X",
                            "extensions": bad_ext,
                            "properties": [{"name": "id", "identity": True}],
                        }
                    ]
                }
            )

    assert parse_duration("24h") == timedelta(hours=24)
    assert parse_duration("P5D") == timedelta(days=5)

    # Retuning extensions skips refit writes
    store = SqliteStore.create(tmp_path / "ext.sqlite")
    kb = KnowledgeBase.create(store, ont)
    try:
        retuned = Ontology.model_validate(EXTENDED_ONTOLOGY)
        retuned.entity_type("Convention").extensions["tinderbox"]["bronze_ttl"] = "10d"
        assert kb.refit(retuned) == []
    finally:
        store.close()


async def test_default_tier_bronze_ttl_and_structured_grounding_roundtrip(tmp_path: Path) -> None:
    """EntityType.extensions.tinderbox automatically stamps default_tier and bronze_ttl/silver_ttl,
    and structured Grounding round-trips cleanly while preserving plain-string compatibility."""
    store = SqliteStore.create(tmp_path / "kb.sqlite")
    kb = KnowledgeBase.create(store, Ontology.model_validate(EXTENDED_ONTOLOGY))
    try:
        await kb.put("Task", {"task_id": "T-1", "outcome": "done"})
        t1 = await kb.at("Task", "T-1")
        assert t1.tier == "gold"
        assert t1.valid_to is None

        await kb.put("Convention", {"conv_id": "C-1", "summary": "Always run pytest -q"})
        c1 = await kb.at("Convention", "C-1")
        assert c1.tier == "bronze"
        assert c1.valid_to is not None  # auto-stamped 7d bronze_ttl

        g = Grounding(
            scheme="witness",
            summary="Verified by merged Task T-1",
            score=1.0,
            refs=[Ref(type="Task", id="T-1")],
            verifier="promoter-conventions",
            metadata={"commit": "abc123"},
        )
        promoted = await kb.promote("Convention", "C-1", tier="silver", actor="promoter", grounding=g)
        assert promoted.tier == "silver"
        assert promoted.grounding == "Verified by merged Task T-1"
        assert promoted.grounding_detail is not None
        assert promoted.grounding_detail.scheme == "witness"
        assert promoted.grounding_detail.refs == [Ref(type="Task", id="T-1")]
        assert promoted.grounding_detail.metadata == {"commit": "abc123"}

        # Revoke preserves structured grounding detail while appending reason
        revoked = await kb.revoke("Convention", "C-1", actor="promoter", reason="superseded")
        assert revoked.status == "revoked"
        assert revoked.grounding_detail is not None
        assert revoked.grounding_detail.metadata["retracted_reason"] == "superseded"
    finally:
        store.close()


async def test_knowledge_tools_min_tier_and_active_only_filtering(tmp_path: Path) -> None:
    """KnowledgeTools with min_tier='silver' and active_only=True hides Bronze and revoked records."""
    with KnowledgeService.create(tmp_path / "svc", Ontology.model_validate(EXTENDED_ONTOLOGY)) as svc:
        await svc.administration.grant("reader", "*:read")
        await svc.knowledge.put("Task", {"task_id": "T-1", "outcome": "done"})
        await svc.knowledge.put("Convention", {"conv_id": "C-bronze", "summary": "Bronze hunch about caching"})
        await svc.knowledge.put("Convention", {"conv_id": "C-silver", "summary": "Silver rule about caching"})
        await svc.knowledge.promote("Convention", "C-silver", tier="silver", actor="p", grounding="eval:1")
        await svc.knowledge.put("Convention", {"conv_id": "C-revoked", "summary": "Revoked rule about caching"})
        await svc.knowledge.promote("Convention", "C-revoked", tier="silver", actor="p", grounding="eval:2")
        await svc.knowledge.revoke("Convention", "C-revoked", actor="p", reason="obsolete")
        await svc.knowledge.link(Ref(type="Convention", id="C-bronze"), "grounded_by", Ref(type="Task", id="T-1"))
        await svc.knowledge.link(Ref(type="Convention", id="C-silver"), "grounded_by", Ref(type="Task", id="T-1"))

        class _ReaderTools(KnowledgeTools):
            def role(self, ctx: RunContext) -> str:  # type: ignore[override]
                return "reader"

        tools = _ReaderTools(svc, min_tier="silver", active_only=True)
        ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())  # type: ignore[arg-type]

        # Bronze & revoked excluded from find, search, neighbours, and get
        found = await tools.find(ctx, "Convention")
        assert [e["id"] for e in found] == ["C-silver"]

        hits = await tools.search(ctx, "caching", type="Convention")
        assert [h["entity"]["id"] for h in hits] == ["C-silver"]

        nb = await tools.neighbours(ctx, "Task", "T-1", "grounded_by", incoming=True)
        assert [e["id"] for e in nb] == ["C-silver"]

        with pytest.raises(ToolFailed):
            await tools.get(ctx, "Convention", "C-bronze")
        with pytest.raises(ToolFailed):
            await tools.get(ctx, "Convention", "C-revoked")
        assert (await tools.get(ctx, "Convention", "C-silver"))["id"] == "C-silver"


async def test_bridge_tier_precedence_and_startup_scope_enforcement(tmp_path: Path) -> None:
    """Bridge resolves tiers as per-fact > bridge default_tier > EntityType.default_tier > bronze,
    and GatedBridge.check() fails fast if required tier scopes are missing."""
    charter_src = """\
protocol RecordClaim {
  roles { clerk: Agent; desk: Agent; }
  bindings {
    claimId: String @key;
    taskId: String;
    text: String;
  }
  messages {
    clerk -> desk.Submit { out claimId; out taskId; out text; }
  }
}
"""
    docs = Compiler().compile(parse_charter(charter_src))
    doc = next(iter(docs.values())) if isinstance(docs, dict) else docs[0]
    proto = doc.protocol if hasattr(doc, "protocol") else doc

    facts = Facts.from_mapping(
        {
            "RecordClaim": {
                "Submit": [
                    {"entity": "Claim", "id": "claimId", "set": {"text": "text"}},
                    {"entity": "Task", "id": "taskId", "set": {}, "tier": "silver"},
                ]
            }
        }
    )

    with KnowledgeService.create(tmp_path / "svc", Ontology.model_validate(EXTENDED_ONTOLOGY)) as svc:
        log = SqliteLog.create(tmp_path / "host.log")
        try:
            admin = svc.administration
            for scope in ("Claim:write", "Task:write", "knowledge.marks:read", "knowledge.marks:write"):
                await admin.grant("bridge", scope)

            # Bridge with default_tier="gold" requires knowledge.gold:write for Claim -> fails fast!
            b_gold = GatedBridge(log, svc, "bridge", [proto], facts, default_tier="gold")
            with pytest.raises(PermissionDeniedError, match="knowledge.gold:write"):
                await b_gold.check()

            # Grant gold (which also permits silver) -> check passes and projections stamp exact tiers!
            await admin.grant("bridge", "knowledge.gold:write")
            await b_gold.check()
            changes = b_gold.changes(
                {
                    "form": FORM,
                    "kind": SENT,
                    "message": {
                        "protocol": proto.content_hash,
                        "message": "Submit",
                        "keys": {"claimId": "CL-1"},
                        "in": {},
                        "out": {"taskId": "T-9", "text": "Fender bender"},
                    },
                },
                svc.knowledge.ontology,
            )
            assert isinstance(changes[0], Merge) and changes[0].tier == "gold"  # bridge default_tier beat Claim's bronze
            assert isinstance(changes[1], Merge) and changes[1].tier == "silver"  # per-fact tier beat bridge default_tier
            await (await svc.for_role("bridge")).apply(changes)
            assert (await svc.knowledge.at("Claim", "CL-1")).tier == "gold"
            assert (await svc.knowledge.at("Task", "T-9")).tier == "silver"
        finally:
            log.close()


async def test_promotion_toolbox_logit_calibration_and_durable_promoter(tmp_path: Path) -> None:
    """Exercises logit-calibrated VLM confidence, 3-band promote/escalate/keep_bronze,
    corroboration, witness, ROI, combinators, and durable entity_versions.seq Promoter."""
    # 1. Logit-calibrated confidence catches overconfident low-prob self-report:
    # Model outputs "4" out of 5 (0.80) but assigned only 0.40 prob -> calibrated = 0.32!
    low_cal = logit_calibrated_score(4, 5, math.log(0.40))
    high_cal = logit_calibrated_score(5, 5, math.log(0.92))
    assert pytest.approx(low_cal, abs=1e-6) == 0.32
    assert pytest.approx(high_cal, abs=1e-6) == 0.92
    exp_score = expected_distribution_score({1: -4.0, 4: -0.5, 5: -1.0}, max_score=5.0)
    assert 0.80 < exp_score < 0.90

    with KnowledgeService.create(tmp_path / "svc", Ontology.model_validate(EXTENDED_ONTOLOGY)) as svc:
        admin = svc.administration
        for scope in (
            "Claim:read", "Claim:write",
            "Convention:read", "Convention:write",
            "Task:read", "Task:write",
            "knowledge.marks:read", "knowledge.marks:write",
            "knowledge.silver:write",
        ):
            await admin.grant("promoter", scope)

        # Seed three Claims with low, medium (escalate band), and high calibrated confidence
        await svc.knowledge.put("Claim", {"claim_id": "CL-low", "text": "blurry scan", "confidence": low_cal})
        await svc.knowledge.put("Claim", {"claim_id": "CL-mid", "text": "ambiguous scan", "confidence": 0.68})
        await svc.knowledge.put("Claim", {"claim_id": "CL-high", "text": "crisp scan", "confidence": high_cal})

        escalated: list[tuple[str, str]] = []

        class _HookedPromoter(GatedPromoter):
            async def on_escalate(self, version: EntityVersion, decision: Any) -> None:
                escalated.append((version.id, decision.reason))

        clf = build_classifier({"kind": "confidence", "min_promote": 0.85, "min_escalate": 0.55})
        promoter = _HookedPromoter(svc, "promoter", ["Claim"], clf, name="promoter:claims")
        await promoter.check()

        outcomes = await promoter.step()
        by_id = {ref.id: dec.action for ref, dec in outcomes}
        assert by_id == {"CL-low": "keep_bronze", "CL-mid": "escalate", "CL-high": "promote"}
        assert (await svc.knowledge.at("Claim", "CL-low")).tier == "bronze"
        assert (await svc.knowledge.at("Claim", "CL-mid")).tier == "bronze"
        assert (await svc.knowledge.at("Claim", "CL-mid")).status == "active"  # RecordStatus stays pure!
        assert (await svc.knowledge.at("Claim", "CL-high")).tier == "silver"
        assert len(escalated) == 1 and escalated[0][0] == "CL-mid"

        # Second step is a no-op (cursor advanced); rewind is idempotent (already-promoted CL-high skipped)
        assert await promoter.step() == []
        await promoter.rewind(0)
        replayed = await promoter.step()
        assert {ref.id for ref, _ in replayed} == {"CL-low", "CL-mid"}

        # 2. Corroboration + Witness AllOf combinator on Convention
        await svc.knowledge.put("Task", {"task_id": "T-ok", "outcome": "done"})
        await svc.knowledge.apply([Put(type="Convention", properties={"conv_id": "C-1", "summary": "Pin deps"}, authored_by="worker-1")])
        await svc.knowledge.link(Ref(type="Convention", id="C-1"), "grounded_by", Ref(type="Task", id="T-ok"))

        all_of = AllOfPromoter(
            [
                CorroborationPromoter(min_sources=2, distinct_authors=True),
                WitnessPromoter(link_type="grounded_by", target_property="outcome", expected_value="done"),
            ]
        )
        p_kb = await svc.for_role("promoter")
        # Single author fails corroboration even though witness exists
        d1, v1 = await evaluate_and_apply(p_kb, Ref(type="Convention", id="C-1"), all_of, actor="promoter")
        assert d1.action == "keep_bronze" and v1.tier == "bronze"

        # Second independent author corroborates -> AllOf promotes to Silver!
        await svc.knowledge.apply([Merge(type="Convention", properties={"conv_id": "C-1", "summary": "Pin deps"}, authored_by="reviewer-1")])
        d2, v2 = await evaluate_and_apply(p_kb, Ref(type="Convention", id="C-1"), all_of, actor="promoter")
        assert d2.action == "promote" and v2.tier == "silver"
        assert v2.grounding_detail is not None and Ref(type="Task", id="T-ok") in v2.grounding_detail.refs

        # 3. Generalized ROI promoter + AnyOf
        await svc.knowledge.put("Convention", {"conv_id": "C-roi", "summary": "Check produce"})
        roi_clf = ROIPromoter(lambda ver, kb, sig: (3, 9.0, 4.0, "3 catches, 9 saved vs 4 spent"))
        d3, v3 = await evaluate_and_apply(p_kb, Ref(type="Convention", id="C-roi"), roi_clf, actor="promoter")
        assert d3.action == "promote" and v3.tier == "silver"
        assert v3.grounding_detail is not None and v3.grounding_detail.score == 5.0

        any_of = AnyOfPromoter([ConfidencePromoter(min_promote=0.99), AutoPromoter()])
        await svc.knowledge.put("Claim", {"claim_id": "CL-auto", "text": "trusted"})
        d4, v4 = await evaluate_and_apply(p_kb, Ref(type="Claim", id="CL-auto"), any_of, actor="promoter")
        assert d4.action == "promote" and v4.tier == "silver"


async def test_promoter_plugin_mounts_in_firebox_and_promotes_live_bronze_writes(tmp_path: Path) -> None:
    """PromoterPlugin resolves via Firebox entry point, fails fast if knowledge.silver:write is missing,
    and automatically promotes qualifying Bronze arrivals in the background."""
    import asyncio

    from firebox import Entry, Kernel, NotActive, plugins

    kb_dir = tmp_path / "kb"
    with KnowledgeService.create(kb_dir, Ontology.model_validate(EXTENDED_ONTOLOGY)) as svc:
        for scope in ("Claim:read", "Claim:write", "knowledge.marks:read", "knowledge.marks:write"):
            await svc.administration.grant("promo-role", scope)

    entries = [
        Entry(id="knowledge", name="knowledge-server", config={"directory": "kb"}),
        Entry(
            id="promote-claims",
            name="tinderbox.promotion:PromoterPlugin",
            config={
                "as": "promo-role",
                "types": ["Claim"],
                "idle": 0.05,
                "classifier": {"kind": "confidence", "min_promote": 0.85},
            },
        ),
    ]

    # Missing knowledge.silver:write -> fails fast at mount time!
    with pytest.raises(NotActive, match="knowledge.silver:write"):
        await Kernel(plugins(entries), root=tmp_path).start(strict=True)

    # Grant knowledge.silver:write -> mounts cleanly and promotes high-confidence Bronze Claim!
    with KnowledgeService.open(kb_dir) as svc:
        await svc.administration.grant("promo-role", "knowledge.silver:write")

    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        service = kernel.get(KnowledgeService)
        promoter = kernel.get(Promoter)
        assert isinstance(promoter, GatedPromoter) and promoter.name == "promoter:promote-claims"
        await service.knowledge.put("Claim", {"claim_id": "CL-live", "text": "verified", "confidence": 0.93})
        await service.knowledge.put("Claim", {"claim_id": "CL-weak", "text": "noisy", "confidence": 0.40})
        for _ in range(40):
            if (await service.knowledge.at("Claim", "CL-live")).tier == "silver":
                break
            await asyncio.sleep(0.05)
        assert (await service.knowledge.at("Claim", "CL-live")).tier == "silver"
        assert (await service.knowledge.at("Claim", "CL-weak")).tier == "bronze"

