"""Knowledge-graph scope partitioning tests across storage, service, REST, tools, and bridge."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tinderbox.bridge import EntityFact, Facts
from tinderbox.knowledge import (
    DEFAULT_SCOPE,
    KnowledgeBase,
    Merge,
    NotFoundError,
    Ontology,
    Patch,
    Put,
    Ref,
    SqliteStore,
    parse_query_params,
)
from tinderbox.knowledge.sqlite import APPLICATION_ID, FORM
from tinderbox.rest import create_app
from tinderbox.service import KnowledgeService
from tinderbox.tools import KnowledgeTools

ONTOLOGY = {
    "entity_types": [
        {
            "label": "Concept",
            "properties": [
                {"name": "concept_id", "identity": True},
                {"name": "name", "required": True},
                {"name": "summary"},
            ],
        },
        {
            "label": "Ticket",
            "properties": [
                {"name": "ticket_id", "identity": True},
                {"name": "summary"},
            ],
        },
    ],
    "relationships": [
        {"type": "refines", "source": "Concept", "target": "Concept"},
    ],
}


def _make_kb(tmp_path: Path, name: str = "kb.sqlite") -> KnowledgeBase:
    store = SqliteStore.create(tmp_path / name)
    return KnowledgeBase.create(store, Ontology.model_validate(ONTOLOGY))


async def test_scope_crud_filtering_search_links_and_versions(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        # Default scope and explicit scopes
        c_def = await kb.put("Concept", {"concept_id": "def:1", "name": "Default", "summary": "disposal pattern"})
        assert c_def.scope == DEFAULT_SCOPE

        c_glob = await kb.put(
            "Concept",
            {"concept_id": "eng:lifo", "name": "ReverseOrderDisposal", "summary": "teardown in reverse creation order"},
            scope="global",
        )
        c_flint = await kb.put(
            "Concept",
            {"concept_id": "flint:ext", "name": "ExtensionRegistry", "summary": "flint service locator teardown"},
            scope="project:flint",
        )
        c_acme = await kb.put(
            "Concept",
            {"concept_id": "acme:ext", "name": "AcmeRegistry", "summary": "acme service locator teardown"},
            scope="project:acme",
        )
        t_acme = await kb.put(
            "Ticket",
            {"ticket_id": "T-1", "summary": "teardown crash in acme"},
            scope="project:acme",
        )
        assert c_glob.scope == "global"
        assert c_flint.scope == "project:flint"
        assert c_acme.scope == "project:acme"
        assert t_acme.scope == "project:acme"

        # Blank scopes fail loudly
        with pytest.raises(ValueError, match="non-empty"):
            await kb.put("Concept", {"concept_id": "bad", "name": "Bad"}, scope="   ")
        with pytest.raises(ValueError, match="non-empty"):
            await kb.find("Concept", scopes=[""])
        with pytest.raises(ValueError, match="non-empty"):
            await kb.search("teardown", scopes=["  "])

        # list_scopes
        assert await kb.list_scopes() == ["default", "global", "project:acme", "project:flint"]
        assert await kb.list_scopes(type="Ticket") == ["project:acme"]

        # find with scopes + PostgREST filters
        flint_visible = await kb.find("Concept", scopes=["global", "project:flint"])
        assert [e.id for e in flint_visible] == ["eng:lifo", "flint:ext"]
        assert await kb.find("Concept", scopes=[]) == []
        filtered = await kb.find("Concept", parse_query_params({"name": "ilike.*registry*"}), scopes=["global", "project:flint"])
        assert [e.id for e in filtered] == ["flint:ext"]

        # search with scopes isolates both across projects and across entity types
        all_hits = await kb.search("teardown")
        assert {h.entity.id for h in all_hits} == {"eng:lifo", "flint:ext", "acme:ext", "T-1"}

        flint_hits = await kb.search("teardown", scopes=["global", "project:flint"])
        assert {h.entity.id for h in flint_hits} == {"eng:lifo", "flint:ext"}
        assert (await kb.search("teardown", type="Concept", scopes=["project:acme"]))[0].entity.id == "acme:ext"
        assert await kb.search("teardown", scopes=[]) == []

        # Cross-scope links work natively; neighbours can optionally filter by scope
        await kb.link(c_flint.ref, "refines", c_glob.ref)
        await kb.link(c_acme.ref, "refines", c_glob.ref)
        assert {e.id for e in await kb.neighbours(c_glob.ref, "refines", incoming=True)} == {"flint:ext", "acme:ext"}
        assert [e.id for e in await kb.neighbours(c_glob.ref, "refines", incoming=True, scopes=["project:flint"])] == ["flint:ext"]

        # Patch without scope preserves scope; patch with scope updates scope and records version history
        patched = await kb.patch("Concept", "flint:ext", {"summary": "updated flint locator teardown"})
        assert patched.scope == "project:flint"
        moved = await kb.patch("Concept", "flint:ext", {"summary": "promoted to global"}, scope="global")
        assert moved.scope == "global"
        hist = await kb.history("Concept", "flint:ext")
        assert [v.scope for v in hist] == ["project:flint", "project:flint", "global"]

        # Promote preserves scope; find_versions and history_since filter by scopes
        promoted = await kb.promote("Concept", "flint:ext", tier="silver", actor="op", grounding="test:ok")
        assert promoted.scope == "global"
        glob_vers = await kb.find_versions("Concept", scopes=["global"])
        assert {v.id for v in glob_vers} == {"eng:lifo", "flint:ext"}
        acme_hist = await kb.history_since(0, types=["Concept"], scopes=["project:acme"])
        assert [v.id for v in acme_hist] == ["acme:ext"]

        # Batch Put / Merge / Patch carry scope cleanly
        await kb.apply([
            Put(type="Concept", properties={"concept_id": "b:1", "name": "B1"}, scope="project:beta"),
            Merge(type="Concept", properties={"concept_id": "b:1", "summary": "merged"}),
            Patch(type="Concept", id="b:1", properties={"summary": "patched"}),
        ])
        assert (await kb.get("Concept", "b:1")).scope == "project:beta"
    finally:
        kb.store.close()


def test_sqlite_store_auto_upgrades_form_5_to_form_6(tmp_path: Path) -> None:
    db = tmp_path / "form5.sqlite"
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
        conn.execute(
            """CREATE TABLE entity_versions (
                   seq INTEGER PRIMARY KEY, type TEXT NOT NULL, id TEXT NOT NULL,
                   version INTEGER NOT NULL, op TEXT NOT NULL, properties TEXT,
                   tier TEXT NOT NULL DEFAULT 'bronze', status TEXT NOT NULL DEFAULT 'active',
                   valid_from TEXT NOT NULL, valid_to TEXT, recorded_at TEXT NOT NULL,
                   superseded_at TEXT, authored_by TEXT, grounding TEXT)"""
        )
        conn.execute("INSERT INTO ontology VALUES (1, ?)", (json.dumps(ONTOLOGY),))
        conn.execute("INSERT INTO entities VALUES ('Concept', 'C-old')")
        conn.execute("INSERT INTO attributes VALUES ('Concept', 'C-old', 'concept_id', '\"C-old\"', 'C-old', NULL)")
        conn.execute("INSERT INTO attributes VALUES ('Concept', 'C-old', 'name', '\"Legacy\"', 'Legacy', NULL)")
        conn.execute("INSERT INTO search VALUES ('Concept', 'C-old', 'name', 'legacy')")
        conn.execute(
            """INSERT INTO entity_versions
               (type, id, version, op, properties, tier, status, valid_from, valid_to, recorded_at, superseded_at, authored_by, grounding)
               VALUES ('Concept', 'C-old', 1, 'put', '{"concept_id":"C-old","name":"Legacy"}', 'gold', 'active',
                       '2026-01-01T00:00:00.000000Z', NULL, '2026-01-01T00:00:00.000000Z', NULL, NULL, NULL)"""
        )
        conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        conn.execute("PRAGMA user_version = 5")
    conn.close()

    with SqliteStore.open(db) as store:
        assert store.entity_scope(Ref(type="Concept", id="C-old")) == DEFAULT_SCOPE
        assert store.list_scopes() == [DEFAULT_SCOPE]
        hist = store.history(Ref(type="Concept", id="C-old"))
        assert len(hist) == 1 and hist[0].scope == DEFAULT_SCOPE
        assert len(store.candidates(["leg"], "Concept", 10, scopes=[DEFAULT_SCOPE])) == 1
        assert store.candidates(["leg"], "Concept", 10, scopes=["global"]) == []

    check = sqlite3.connect(db)
    (ver,) = check.execute("PRAGMA user_version").fetchone()
    check.close()
    assert ver == FORM == 6


async def test_gated_rest_and_tools_enforce_scope_partitioning(tmp_path: Path) -> None:
    where = tmp_path / "deployment"
    with KnowledgeService.create(where, Ontology.model_validate(ONTOLOGY)) as service:
        admin = service.administration
        await admin.grant("operator", "*:*")
        await admin.grant("reader", "Concept:read")
        alice_key = await admin.add("alice")
        await admin.bind("alice", "operator")
        await admin.add("bob")
        await admin.bind("bob", "reader")

    # REST routes: PUT with ?scope=, GET /entity-scopes, GET /entities with ?scopes=, GET /search with ?scopes=, GET /versions with ?scopes=
    with TestClient(create_app(lambda: KnowledgeService.open(where))) as client:
        tok = client.post("/token", data={"username": "alice", "password": alice_key}).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        r1 = client.put("/entities/Concept/eng:1?scope=global", json={"name": "Outbox", "summary": "atomic relay"}, headers=hdr)
        assert r1.status_code == 200 and r1.json()["scope"] == "global"
        r2 = client.put("/entities/Concept/flint:1?scope=project:flint", json={"name": "FlintOutbox", "summary": "atomic relay"}, headers=hdr)
        assert r2.status_code == 200 and r2.json()["scope"] == "project:flint"
        r3 = client.put("/entities/Concept/acme:1?scope=project:acme", json={"name": "AcmeOutbox", "summary": "atomic relay"}, headers=hdr)
        assert r3.status_code == 200 and r3.json()["scope"] == "project:acme"

        assert client.get("/entity-scopes", headers=hdr).json() == ["global", "project:acme", "project:flint"]

        res_find = client.get("/entities/Concept?scopes=global&scopes=project:flint", headers=hdr)
        assert res_find.status_code == 200
        assert [e["id"] for e in res_find.json()] == ["eng:1", "flint:1"]

        res_search = client.get("/search?q=relay&scopes=global&scopes=project:flint", headers=hdr)
        assert res_search.status_code == 200
        assert {h["entity"]["id"] for h in res_search.json()} == {"eng:1", "flint:1"}

        res_vers = client.get("/versions/Concept?scopes=project:acme", headers=hdr)
        assert res_vers.status_code == 200
        assert [v["id"] for v in res_vers.json()] == ["acme:1"]

    with KnowledgeService.open(where) as service:
        # GatedKnowledge hides unreadable types from list_scopes()
        await service.knowledge.put("Ticket", {"ticket_id": "T-secret", "summary": "secret"}, scope="tickets-only")
        reader_kb = await service.for_role("reader")
        assert await reader_kb.list_scopes() == ["global", "project:acme", "project:flint"]

        # KnowledgeTools configured with scopes=[global, project:flint] enforces strict partition
        class _ScopedTools(KnowledgeTools):
            def role(self, ctx):  # type: ignore[override]
                return "reader"

        tools = _ScopedTools(service, scopes=["global", "project:flint"])
        assert {e["id"] for e in await tools._find(None, "Concept", None)} == {"eng:1", "flint:1"}  # type: ignore[arg-type]
        assert {h["entity"]["id"] for h in await tools._search(None, "relay", "Concept", 10)} == {"eng:1", "flint:1"}  # type: ignore[arg-type]
        # Trying to request an out-of-partition scope returns empty (intersection with allowed scopes)
        assert await tools._find(None, "Concept", None, scopes=["project:acme"]) == []  # type: ignore[arg-type]
        # Direct get on out-of-partition entity raises NotFoundError
        with pytest.raises(NotFoundError):
            await tools._get(None, "Concept", "acme:1")  # type: ignore[arg-type]


def test_bridge_entity_fact_projects_scope() -> None:
    facts = Facts.from_mapping(
        {"Proto": {"Msg": [EntityFact(entity="Concept", id="cid", set={"name": "cname"}, scope="project:flint")]}}
    )
    changes = facts.changes("Proto", "Msg", {"cid": "c-1", "cname": "Foo"}, Ontology.model_validate(ONTOLOGY))
    assert len(changes) == 1
    assert isinstance(changes[0], Merge)
    assert changes[0].scope == "project:flint"
