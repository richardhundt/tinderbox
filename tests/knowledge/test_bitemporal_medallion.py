"""Tests for v0.4.0 native bi-temporal storage, medallion authority tiers,
FORM 3 -> FORM 4 store migration, REST routes, and KnowledgeTools ergonomics."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tinderbox.gate import PermissionDeniedError
from tinderbox.knowledge import (
    AuthorityError,
    KnowledgeBase,
    NotFoundError,
    Ontology,
    Ref,
    SqliteStore,
)
from tinderbox.knowledge.sqlite import APPLICATION_ID, FORM
from tinderbox.rest import create_app
from tinderbox.service import KnowledgeService
from tinderbox.tools import KnowledgeTools

ONTOLOGY = {
    "entity_types": [
        {
            "label": "Rule",
            "properties": [
                {"name": "rule_id", "identity": True},
                {"name": "summary", "required": True},
                {"name": "tier"},
                {"name": "status"},
                {"name": "valid_from"},
                {"name": "valid_to"},
                {"name": "authored_by"},
                {"name": "grounding"},
            ],
        },
        {
            "label": "Note",
            "properties": [
                {"name": "note_id", "identity": True},
                {"name": "body", "required": True},
            ],
        },
    ],
    "relationships": [
        {"type": "supersedes", "source": "Rule", "target": "Rule"},
    ],
}


async def test_bitemporal_history_time_travel_and_delete_preservation(tmp_path: Path) -> None:
    """Every put, patch, revoke, and delete appends an immutable version row,
    allowing exact point-in-time reconstruction even after overwrites or deletes."""
    store = SqliteStore.create(tmp_path / "kb.sqlite")
    kb = KnowledgeBase.create(store, Ontology.model_validate(ONTOLOGY))
    try:
        await kb.put("Note", {"note_id": "N-1", "body": "initial observation"})
        v1 = (await kb.history("Note", "N-1"))[-1]
        assert v1.version == 1
        assert v1.op == "put"
        assert v1.tier == "bronze"
        assert v1.properties == {"note_id": "N-1", "body": "initial observation"}
        assert v1.superseded_at is None

        await kb.patch("Note", "N-1", {"body": "revised observation"})
        hist = await kb.history("Note", "N-1")
        assert len(hist) == 2
        assert hist[0].superseded_at == hist[1].recorded_at
        assert hist[1].version == 2
        assert hist[1].properties == {"note_id": "N-1", "body": "revised observation"}

        # Bi-temporal query at v1's recorded_at sees the original value
        at_v1 = await kb.at("Note", "N-1", recorded_at=v1.recorded_at)
        assert at_v1.version == 1
        assert at_v1.properties == {"note_id": "N-1", "body": "initial observation"}

        # Delete creates a tombstone version while preserving v1 and v2 in history
        await kb.delete("Note", "N-1")
        hist_after = await kb.history("Note", "N-1")
        assert [v.op for v in hist_after] == ["put", "put", "delete"]
        assert hist_after[-1].properties is None

        with pytest.raises(NotFoundError):
            await kb.at("Note", "N-1")
        # Time-travel before delete still recovers v2!
        recovered = await kb.at("Note", "N-1", recorded_at=hist[1].recorded_at)
        assert recovered.version == 2
        assert recovered.properties == {"note_id": "N-1", "body": "revised observation"}
    finally:
        store.close()


async def test_medallion_gates_and_wildcards_never_grant_silver_or_gold(tmp_path: Path) -> None:
    """Wildcards (`*:*`) NEVER confer `knowledge.silver:write` or `knowledge.gold:write`;
    Silver requires `knowledge.silver:write` + empirical grounding, and Gold records are
    protected against unauthorized put/patch/revoke/delete."""
    with KnowledgeService.create(tmp_path / "svc", Ontology.model_validate(ONTOLOGY)) as svc:
        admin = svc.administration
        await admin.grant("agent", "*:*")  # Broad wildcard must NOT allow silver or gold promotion!
        await admin.grant("promoter", "Rule:read")
        await admin.grant("promoter", "Rule:write")
        await admin.grant("promoter", "knowledge.silver:write")
        await admin.grant("operator", "Rule:read")
        await admin.grant("operator", "Rule:write")
        await admin.grant("operator", "knowledge.gold:write")

        agent_kb = await svc.for_role("agent")
        promoter_kb = await svc.for_role("promoter")
        op_kb = await svc.for_role("operator")

        await agent_kb.put("Rule", {"rule_id": "R-1", "summary": "Always validate inputs."})

        # Agent holding *:* CANNOT self-promote to Silver or forge Gold via Put.tier or properties
        with pytest.raises(PermissionDeniedError, match="knowledge.silver:write"):
            await agent_kb.promote("Rule", "R-1", tier="silver", actor="agent", grounding="trust me")
        await agent_kb.put("Rule", {"rule_id": "R-forge", "summary": "Domain tier prop ignored", "tier": "gold"})
        assert (await agent_kb.at("Rule", "R-forge")).tier == "bronze"
        await agent_kb.delete("Rule", "R-forge")
        from tinderbox.knowledge import Put
        with pytest.raises(PermissionDeniedError, match="knowledge.gold:write"):
            await agent_kb.apply([Put(type="Rule", properties={"rule_id": "R-forge2", "summary": "Explicit gold"}, tier="gold")])

        # Promoter without grounding fails with AuthorityError
        with pytest.raises(AuthorityError, match="empirical grounding"):
            await promoter_kb.promote("Rule", "R-1", tier="silver", actor="promoter")

        # Promoter holding knowledge.silver:write + grounding succeeds and stamps 30d TTL
        silver = await promoter_kb.promote("Rule", "R-1", tier="silver", actor="promoter", grounding="commit:abc123")
        assert silver.tier == "silver"
        assert silver.grounding == "commit:abc123"
        assert silver.valid_to is not None

        # Promoter CANNOT promote to Gold
        with pytest.raises(PermissionDeniedError, match="knowledge.gold:write"):
            await promoter_kb.promote("Rule", "R-1", tier="gold", actor="promoter")

        # Operator holding knowledge.gold:write CAN promote to Gold (clears TTL)
        gold = await op_kb.promote("Rule", "R-1", tier="gold", actor="oscar")
        assert gold.tier == "gold"
        assert gold.valid_to is None

        # Neither agent nor promoter can mutate, revoke, or delete a Gold entity
        with pytest.raises(PermissionDeniedError, match="knowledge.gold:write"):
            await agent_kb.patch("Rule", "R-1", {"summary": "Tampered"})
        with pytest.raises(PermissionDeniedError, match="knowledge.gold:write"):
            await promoter_kb.revoke("Rule", "R-1", actor="promoter", reason="nope")
        with pytest.raises(PermissionDeniedError, match="knowledge.gold:write"):
            await agent_kb.delete("Rule", "R-1")

        # Query versions by min_tier
        await agent_kb.put("Rule", {"rule_id": "R-2", "summary": "Bronze hunch."})
        binding = await agent_kb.find_versions("Rule", min_tier="silver")
        assert [v.id for v in binding] == ["R-1"]
        all_v = await agent_kb.find_versions("Rule", min_tier="bronze")
        assert [v.id for v in all_v] == ["R-1", "R-2"]

        # Supersede R-1 with R-3
        await op_kb.put("Rule", {"rule_id": "R-3", "summary": "Updated canon rule."})
        rev = await op_kb.revoke("Rule", "R-1", actor="oscar", reason="replaced", superseded_by="R-3")
        assert rev.status == "superseded"
        assert rev.valid_to is not None
        links = await op_kb.links(type="supersedes")
        assert any(lk.source == Ref(type="Rule", id="R-3") and lk.target == Ref(type="Rule", id="R-1") for lk in links)

        # Valid-time query after revocation excludes R-1, while history still has all versions
        after = (datetime.now(timezone.utc) + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with pytest.raises(NotFoundError):
            await op_kb.at("Rule", "R-1", valid_at=after)
        assert [v.op for v in await op_kb.history("Rule", "R-1")] == ["put", "promote", "promote", "revoke"]


def test_sqlite_store_auto_upgrades_form_3_and_4_to_form_5(tmp_path: Path) -> None:
    """Opening an existing FORM=3 or FORM=4 store upgrades it cleanly in place to FORM=5 (`entity_versions`)."""
    db = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("CREATE TABLE entities (type TEXT NOT NULL, id TEXT NOT NULL, PRIMARY KEY (type, id)) WITHOUT ROWID")
        conn.execute(
            "CREATE TABLE attributes (type TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,"
            " value TEXT NOT NULL, text TEXT, number REAL, PRIMARY KEY (type, id, name)) WITHOUT ROWID"
        )
        conn.execute(
            "CREATE TABLE links (source_type TEXT NOT NULL, source_id TEXT NOT NULL, type TEXT NOT NULL,"
            " target_type TEXT NOT NULL, target_id TEXT NOT NULL,"
            " PRIMARY KEY (source_type, source_id, type, target_type, target_id)) WITHOUT ROWID"
        )
        conn.execute("CREATE TABLE ontology (one INTEGER PRIMARY KEY CHECK (one = 1), document TEXT NOT NULL)")
        conn.execute("CREATE TABLE marks (name TEXT PRIMARY KEY, document TEXT NOT NULL) WITHOUT ROWID")
        conn.execute("CREATE VIRTUAL TABLE search USING fts5 (type UNINDEXED, id UNINDEXED, name UNINDEXED, body, tokenize = 'trigram case_sensitive 1')")
        conn.execute("INSERT INTO ontology VALUES (1, ?)", (json.dumps(ONTOLOGY),))
        conn.execute("INSERT INTO entities VALUES ('Rule', 'R-old')")
        conn.execute("INSERT INTO attributes VALUES ('Rule', 'R-old', 'rule_id', '\"R-old\"', 'R-old', NULL)")
        conn.execute("INSERT INTO attributes VALUES ('Rule', 'R-old', 'summary', '\"Legacy rule\"', 'Legacy rule', NULL)")
        conn.execute("INSERT INTO attributes VALUES ('Rule', 'R-old', 'tier', '\"gold\"', 'gold', NULL)")
        conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        conn.execute("PRAGMA user_version = 3")
    conn.close()

    with SqliteStore.open(db) as upgraded:
        assert upgraded.entity(Ref(type="Rule", id="R-old")) == {"rule_id": "R-old", "summary": "Legacy rule", "tier": "gold"}
        hist = upgraded.history(Ref(type="Rule", id="R-old"))
        assert len(hist) == 1
        assert hist[0].version == 1
        assert hist[0].tier == "gold"

    check = sqlite3.connect(db)
    (version,) = check.execute("PRAGMA user_version").fetchone()
    check.close()
    assert version == FORM == 5

    # Also verify FORM=4 (entity_history) upgrades cleanly to FORM=5 (entity_versions)
    db4 = tmp_path / "legacy4.sqlite"
    c4 = sqlite3.connect(db4)
    with c4:
        c4.execute("CREATE TABLE entities (type TEXT NOT NULL, id TEXT NOT NULL, PRIMARY KEY (type, id)) WITHOUT ROWID")
        c4.execute("CREATE TABLE attributes (type TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL, text TEXT, number REAL, PRIMARY KEY (type, id, name)) WITHOUT ROWID")
        c4.execute("CREATE TABLE links (source_type TEXT NOT NULL, source_id TEXT NOT NULL, type TEXT NOT NULL, target_type TEXT NOT NULL, target_id TEXT NOT NULL, PRIMARY KEY (source_type, source_id, type, target_type, target_id)) WITHOUT ROWID")
        c4.execute("CREATE TABLE ontology (one INTEGER PRIMARY KEY CHECK (one = 1), document TEXT NOT NULL)")
        c4.execute("CREATE TABLE marks (name TEXT PRIMARY KEY, document TEXT NOT NULL) WITHOUT ROWID")
        c4.execute("CREATE VIRTUAL TABLE search USING fts5 (type UNINDEXED, id UNINDEXED, name UNINDEXED, body, tokenize = 'trigram case_sensitive 1')")
        c4.execute(
            "CREATE TABLE entity_history (seq INTEGER PRIMARY KEY, type TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL, op TEXT NOT NULL,"
            " properties TEXT, tier TEXT NOT NULL DEFAULT 'bronze', status TEXT NOT NULL DEFAULT 'active', valid_from TEXT NOT NULL,"
            " valid_to TEXT, recorded_at TEXT NOT NULL, superseded_at TEXT, authored_by TEXT, grounding TEXT)"
        )
        c4.execute("CREATE INDEX entity_history_ref ON entity_history (type, id, version)")
        c4.execute("INSERT INTO ontology VALUES (1, ?)", (json.dumps(ONTOLOGY),))
        c4.execute("INSERT INTO entities VALUES ('Rule', 'R-4')")
        c4.execute("INSERT INTO attributes VALUES ('Rule', 'R-4', 'rule_id', '\"R-4\"', 'R-4', NULL)")
        c4.execute("INSERT INTO attributes VALUES ('Rule', 'R-4', 'summary', '\"From v4\"', 'From v4', NULL)")
        c4.execute(
            "INSERT INTO entity_history (type, id, version, op, properties, tier, status, valid_from, valid_to, recorded_at, superseded_at, authored_by, grounding)"
            " VALUES ('Rule', 'R-4', 1, 'put', '{\"rule_id\":\"R-4\",\"summary\":\"From v4\"}', 'silver', 'active', '2026-01-01T00:00:00.000000Z', NULL, '2026-01-01T00:00:00.000000Z', NULL, 'op', 'commit:1')"
        )
        c4.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        c4.execute("PRAGMA user_version = 4")
    c4.close()

    with SqliteStore.open(db4) as up4:
        v = up4.version_at(Ref(type="Rule", id="R-4"))
        assert v is not None and v.tier == "silver" and v.grounding == "commit:1"


async def test_promote_and_revoke_never_mutate_domain_attributes(tmp_path: Path) -> None:
    """Medallion metadata lives solely in `entity_versions` — domain properties named `tier`,
    `status`, or `grounding` are never overwritten by `promote()` or `revoke()`."""
    store = SqliteStore.create(tmp_path / "isolated.sqlite")
    kb = KnowledgeBase.create(store, Ontology.model_validate(ONTOLOGY))
    try:
        await kb.put("Rule", {"rule_id": "R-dom", "summary": "VIP domain data", "tier": "vip-gold", "status": "draft", "grounding": "user-field"})
        assert (await kb.at("Rule", "R-dom")).tier == "bronze"

        sil = await kb.promote("Rule", "R-dom", tier="silver", actor="promoter", grounding="eval:42")
        assert sil.tier == "silver" and sil.grounding == "eval:42"
        ent = await kb.get("Rule", "R-dom")
        assert ent.properties["tier"] == "vip-gold"
        assert ent.properties["status"] == "draft"
        assert ent.properties["grounding"] == "user-field"

        rev = await kb.revoke("Rule", "R-dom", actor="promoter", reason="retired")
        assert rev.status == "revoked"
        assert (await kb.get("Rule", "R-dom")).properties["status"] == "draft"
    finally:
        store.close()


async def test_bitemporal_and_medallion_rest_endpoints(tmp_path: Path) -> None:
    """REST endpoints enforce scopes and expose /history, /at, /versions, /promote, and /revoke."""
    where = tmp_path / "deploy"
    with KnowledgeService.create(where, Ontology.model_validate(ONTOLOGY)) as svc:
        admin = svc.administration
        worker_key = await admin.add("worker")
        await admin.bind("worker", "worker")
        await admin.grant("worker", "Rule:read")
        await admin.grant("worker", "Rule:write")

        promoter_key = await admin.add("promoter")
        await admin.bind("promoter", "promoter")
        await admin.grant("promoter", "Rule:read")
        await admin.grant("promoter", "Rule:write")
        await admin.grant("promoter", "knowledge.silver:write")

        op_key = await admin.add("oscar")
        await admin.bind("oscar", "operator")
        await admin.grant("operator", "Rule:read")
        await admin.grant("operator", "Rule:write")
        await admin.grant("operator", "knowledge.gold:write")

    app = create_app(lambda: KnowledgeService.open(where))
    with TestClient(app) as client:
        w_tok = client.post("/token", data={"username": "worker", "password": worker_key}).json()["access_token"]
        p_tok = client.post("/token", data={"username": "promoter", "password": promoter_key}).json()["access_token"]
        o_tok = client.post("/token", data={"username": "oscar", "password": op_key}).json()["access_token"]
        w_hdr = {"Authorization": f"Bearer {w_tok}"}
        p_hdr = {"Authorization": f"Bearer {p_tok}"}
        o_hdr = {"Authorization": f"Bearer {o_tok}"}

        assert client.put("/entities/Rule/R-1", json={"summary": "v1"}, headers=w_hdr).status_code == 200
        # Worker without knowledge.silver:write -> 403
        assert client.post("/medallion/Rule/R-1/promote", json={"target_tier": "silver", "grounding": "self"}, headers=w_hdr).status_code == 403
        # Ungrounded silver by promoter -> 422
        assert client.post("/medallion/Rule/R-1/promote", json={"target_tier": "silver"}, headers=p_hdr).status_code == 422
        # Grounded silver by promoter -> 200
        r_s = client.post("/medallion/Rule/R-1/promote", json={"target_tier": "silver", "grounding": "eval:iter-022"}, headers=p_hdr)
        assert r_s.status_code == 200 and r_s.json()["tier"] == "silver"
        # Promoter gold -> 403
        assert client.post("/medallion/Rule/R-1/promote", json={"target_tier": "gold"}, headers=p_hdr).status_code == 403
        # Operator gold -> 200
        r_g = client.post("/medallion/Rule/R-1/promote", json={"target_tier": "gold"}, headers=o_hdr)
        assert r_g.status_code == 200 and r_g.json()["tier"] == "gold"

        # History and versions endpoints
        hist = client.get("/history/Rule/R-1", headers=w_hdr)
        assert hist.status_code == 200 and len(hist.json()) == 3
        vers = client.get("/versions/Rule?min_tier=gold", headers=w_hdr)
        assert vers.status_code == 200 and [v["id"] for v in vers.json()] == ["R-1"]

        # Revoke + time-travel /at
        first_ts = hist.json()[0]["recorded_at"]
        assert client.post("/medallion/Rule/R-1/revoke", json={"reason": "deprecated"}, headers=o_hdr).status_code == 200
        at_v1 = client.get(f"/at/Rule/R-1?recorded_at={first_ts}", headers=w_hdr)
        assert at_v1.status_code == 200 and at_v1.json()["version"] == 1


async def test_knowledge_tools_ergonomics_limit_id_lookup_and_hide_types(tmp_path: Path) -> None:
    """KnowledgeTools accepts top-level limit, routes id filters to get(), and supports include_types=False."""
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    with KnowledgeService.create(tmp_path / "svc", Ontology.model_validate(ONTOLOGY)) as svc:
        await svc.administration.grant("reader", "Rule:read")
        await svc.knowledge.put("Rule", {"rule_id": "R-1", "summary": "First"})
        await svc.knowledge.put("Rule", {"rule_id": "R-2", "summary": "Second"})

        class _ReaderTools(KnowledgeTools):
            def role(self, ctx: RunContext) -> str:  # type: ignore[override]
                return "reader"

        tools = _ReaderTools(svc, include_types=False)
        assert "knowledge_types" not in tools.tools
        assert "knowledge_find" in tools.tools

        ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())  # type: ignore[arg-type]
        found_lim = await tools.find(ctx, "Rule", limit=1)
        assert len(found_lim) == 1
        found_eq = await tools.find(ctx, "Rule", query={"id": "eq.R-2"})
        assert [e["id"] for e in found_eq] == ["R-2"]
        found_raw = await tools.find(ctx, "Rule", query={"id": "R-1"})
        assert [e["id"] for e in found_raw] == ["R-1"]
        found_missing = await tools.find(ctx, "Rule", query={"id": "eq.NOPE"})
        assert found_missing == []
