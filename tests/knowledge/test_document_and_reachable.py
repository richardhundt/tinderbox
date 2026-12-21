"""Zero-mock tests for concise bi-directional graph documents, service import/export CLI, and multi-hop reachable traversal."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from tinderbox.gate import PermissionDeniedError
from tinderbox.knowledge import (
    KnowledgeBase,
    Ontology,
    Ref,
    SchemaViolationError,
    SqliteStore,
    compile_document,
    export_document,
)
from tinderbox.rest import create_app
from tinderbox.service import KnowledgeService
from tinderbox.service.__main__ import main as cli_main

ONTOLOGY: dict[str, Any] = {
    "entity_types": [
        {
            "label": "Module",
            "extensions": {"tinderbox": {"default_tier": "gold"}},
            "properties": [
                {"name": "module_id", "identity": True},
                {"name": "description"},
            ],
        },
        {
            "label": "Concept",
            "extensions": {"tinderbox": {"default_tier": "bronze", "bronze_ttl": "30d"}},
            "properties": [
                {"name": "concept_id", "identity": True},
                {"name": "name", "required": True},
                {"name": "meaning"},
            ],
        },
        {
            "label": "Item",
            "properties": [
                {"name": "item_id", "type": "integer", "identity": True},
                {"name": "label", "required": True},
            ],
        },
        {
            "label": "Secret",
            "properties": [
                {"name": "secret_id", "identity": True},
                {"name": "note"},
            ],
        },
    ],
    "relationships": [
        {"type": "imports", "source": "Module", "target": "Module"},
        {"type": "defined_in", "source": "Concept", "target": "Module"},
        {"type": "combines", "source": "Concept", "target": "Concept"},
        # Polymorphic relationship from Concept to both Concept and Module
        {"type": "references", "source": "Concept", "target": "Concept"},
        {"type": "references", "source": "Concept", "target": "Module"},
        # Bridge through Secret for Gate traversal isolation test
        {"type": "links_secret", "source": "Concept", "target": "Secret"},
        {"type": "secret_to_concept", "source": "Secret", "target": "Concept"},
    ],
}


def _make_kb(tmp_path: Path, name: str = "kb.sqlite") -> KnowledgeBase:
    return KnowledgeBase.create(SqliteStore.create(tmp_path / name), Ontology.model_validate(ONTOLOGY))


async def test_concise_document_round_trip_with_scopes_tiers_links_and_polymorphism(tmp_path: Path) -> None:
    src_kb = _make_kb(tmp_path, "src.sqlite")
    dst_kb = _make_kb(tmp_path, "dst.sqlite")
    try:
        global_doc = yaml.safe_load(
            """\
scope: global
tier: gold
authored_by: seed

entities:
  Module:
    eng@1:
      description: Global engineering primitives
  Concept:
    eng@1:ServiceLocator:
      name: ServiceLocator
      meaning: Typed service registry
      $links:
        defined_in: eng@1
    eng@1:ReverseDisposal:
      name: ReverseDisposal
      meaning: LIFO teardown order
      $links:
        defined_in: eng@1
  Item:
    42:
      label: Integer identity entity
"""
        )
        project_doc = yaml.safe_load(
            """\
scope: project:flint

entities:
  Module:
    flint@1:
      description: Flint project concepts
      $links:
        imports: eng@1
  Concept:
    flint@1:ExtensionRegistry:
      name: ExtensionRegistry
      meaning: Scoped lazy service registry
      $tier: gold
      $links:
        defined_in: flint@1
        combines:
          - eng@1:ServiceLocator
          - eng@1:ReverseDisposal
        references:
          - {type: Module, id: eng@1}
          - {type: Concept, id: eng@1:ServiceLocator}
    flint@1:BronzeIdea:
      name: BronzeIdea
      meaning: Unverified bronze proposal
      $links:
        defined_in: flint@1
"""
        )

        await src_kb.apply(compile_document(global_doc, src_kb.ontology))
        await src_kb.apply(compile_document(project_doc, src_kb.ontology))

        # Verify integer identity, scopes, tiers, and links
        item = await src_kb.get("Item", "42")
        assert item.properties == {"item_id": 42, "label": "Integer identity entity"}
        assert item.scope == "global"
        assert (await src_kb.at("Concept", "eng@1:ServiceLocator")).tier == "gold"
        assert (await src_kb.at("Concept", "flint@1:ExtensionRegistry")).tier == "gold"
        assert (await src_kb.at("Concept", "flint@1:BronzeIdea")).tier == "bronze"

        # Export full graph -> YAML -> reload into a fresh store -> verify exact parity
        exported = await export_document(src_kb)
        rendered = yaml.safe_dump(exported, sort_keys=False)
        reloaded = yaml.safe_load(rendered)
        await dst_kb.apply(compile_document(reloaded, dst_kb.ontology))

        exported_again = await export_document(dst_kb)
        assert exported_again == exported

        # Scoped export factors out top-level scope cleanly
        global_only = await export_document(src_kb, scopes=["global"])
        assert global_only["scope"] == "global"
        assert set(global_only["entities"]["Module"].keys()) == {"eng@1"}
        assert "flint@1" not in global_only["entities"]["Module"]

        # Polymorphic relationship preserved as {type, id}
        flint_only = await export_document(src_kb, scopes=["project:flint"])
        assert flint_only["scope"] == "project:flint"
        ext_links = flint_only["entities"]["Concept"]["flint@1:ExtensionRegistry"]["$links"]
        assert ext_links["defined_in"] == "flint@1"
        assert ext_links["combines"] == ["eng@1:ReverseDisposal", "eng@1:ServiceLocator"]
        assert ext_links["references"] == [
            {"type": "Concept", "id": "eng@1:ServiceLocator"},
            {"type": "Module", "id": "eng@1"},
        ]
    finally:
        src_kb.store.close()
        dst_kb.store.close()


async def test_document_modes_raw_changes_pagination_and_loud_errors(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        # 1. Raw list[Change] works directly through compile_document
        raw_changes = [
            {"op": "put", "type": "Module", "scope": "global", "properties": {"module_id": "m@1", "description": "initial"}},
            {"op": "put", "type": "Concept", "scope": "global", "properties": {"concept_id": "m@1:C1", "name": "C1", "meaning": "orig"}},
            {"op": "link", "source": {"type": "Concept", "id": "m@1:C1"}, "type": "defined_in", "target": {"type": "Module", "id": "m@1"}},
        ]
        await kb.apply(compile_document(raw_changes, kb.ontology))
        assert (await kb.get("Concept", "m@1:C1")).properties["meaning"] == "orig"

        # 2. mode="merge" updates selected properties while preserving unspecified ones
        merge_doc = {"entities": {"Concept": [{"concept_id": "m@1:C1", "name": "C1-renamed"}]}}
        await kb.apply(compile_document(merge_doc, kb.ontology, mode="merge"))
        merged = await kb.get("Concept", "m@1:C1")
        assert merged.properties == {"concept_id": "m@1:C1", "name": "C1-renamed", "meaning": "orig"}
        assert merged.scope == "global"

        # 3. Loud validation errors
        with pytest.raises(ValueError, match="unknown top-level key"):
            compile_document({"bogus": 1}, kb.ontology)
        with pytest.raises(ValueError, match="unknown metadata key"):
            compile_document({"entities": {"Module": {"m@1": {"$nope": 1}}}}, kb.ontology)
        with pytest.raises(ValueError, match="multiple target types"):
            compile_document(
                {"entities": {"Concept": {"m@1:C1": {"name": "C1", "$links": {"references": "m@1"}}}}},
                kb.ontology,
            )
        with pytest.raises(SchemaViolationError):
            compile_document(
                {"entities": {"Concept": {"m@1:C1": {"name": "C1", "$links": {"nonexistent": "m@1"}}}}},
                kb.ontology,
            )

        # 4. Export paginates cleanly past the 100-item find() limit
        many = {"scope": "bulk", "entities": {"Item": {i: {"label": f"item-{i}"} for i in range(1, 126)}}}
        await kb.apply(compile_document(many, kb.ontology))
        exported_bulk = await export_document(kb, scopes=["bulk"], types=["Item"])
        assert len(exported_bulk["entities"]["Item"]) == 125
    finally:
        kb.store.close()


def test_service_cli_import_and_export_round_trip(tmp_path: Path) -> None:
    ont_path = tmp_path / "ontology.yml"
    ont_path.write_text(yaml.safe_dump(ONTOLOGY), encoding="utf-8")
    deploy = tmp_path / "deploy"
    assert cli_main(["create", str(deploy), "--ontology", str(ont_path)]) == 0

    seed_path = tmp_path / "seed.yml"
    seed_path.write_text(
        yaml.safe_dump(
            {
                "scope": "global",
                "tier": "gold",
                "entities": {
                    "Module": {"eng@1": {"description": "Core"}},
                    "Concept": {
                        "eng@1:Outbox": {
                            "name": "Outbox",
                            "meaning": "Atomic relay",
                            "$links": {"defined_in": "eng@1"},
                        }
                    },
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    assert cli_main(["import", str(deploy), str(seed_path)]) == 0

    out_yaml = tmp_path / "out.yml"
    assert cli_main(["export", str(deploy), "--scope", "global", "--output", str(out_yaml)]) == 0
    exported_yaml = yaml.safe_load(out_yaml.read_text(encoding="utf-8"))
    assert exported_yaml["scope"] == "global"
    assert exported_yaml["tier"] == "gold"
    assert exported_yaml["entities"]["Concept"]["eng@1:Outbox"]["$links"] == {"defined_in": "eng@1"}

    out_json = tmp_path / "out.json"
    assert cli_main(["export", str(deploy), "--type", "Concept", "--format", "json", "--output", str(out_json)]) == 0
    exported_json = json.loads(out_json.read_text(encoding="utf-8"))
    assert list(exported_json["entities"].keys()) == ["Concept"]

    # Re-import exported YAML into a brand-new deployment
    deploy2 = tmp_path / "deploy2"
    assert cli_main(["create", str(deploy2), "--ontology", str(ont_path)]) == 0
    assert cli_main(["import", str(deploy2), str(out_yaml)]) == 0
    out_yaml2 = tmp_path / "out2.yml"
    assert cli_main(["export", str(deploy2), "--output", str(out_yaml2)]) == 0
    assert yaml.safe_load(out_yaml2.read_text(encoding="utf-8")) == exported_yaml


async def test_gated_and_rest_reachable_blocks_unreadable_intermediate_nodes(tmp_path: Path) -> None:
    where = tmp_path / "deploy"
    with KnowledgeService.create(where, Ontology.model_validate(ONTOLOGY)) as service:
        admin = service.administration
        await admin.grant("operator", "*:*")
        await admin.grant("concept_reader", "Concept:read")
        op_key = await admin.add("op")
        await admin.bind("op", "operator")
        reader_key = await admin.add("reader")
        await admin.bind("reader", "concept_reader")

        await service.knowledge.apply(
            compile_document(
                {
                    "scope": "global",
                    "entities": {
                        "Concept": {
                            "C1": {"name": "C1", "$links": {"combines": "C2", "links_secret": "S1"}},
                            "C2": {"name": "C2", "$links": {"combines": "C3"}},
                            "C3": {"name": "C3", "$scope": "project:flint"},
                            "C_hidden_target": {"name": "HiddenViaSecret"},
                        },
                        "Secret": {
                            "S1": {"note": "classified", "$links": {"secret_to_concept": "C_hidden_target"}},
                        },
                    },
                },
                service.knowledge.ontology,
            )
        )

        # Operator sees both paths (including through Secret)
        op_kb = await service.for_role("operator")
        op_all = await op_kb.reachable(Ref(type="Concept", id="C1"))
        assert {(h.entity.id, h.depth) for h in op_all} == {
            ("C2", 1),
            ("S1", 1),
            ("C3", 2),
            ("C_hidden_target", 2),
        }

        # concept_reader CANNOT traverse through unreadable Secret to discover C_hidden_target!
        reader_kb = await service.for_role("concept_reader")
        reader_all = await reader_kb.reachable(Ref(type="Concept", id="C1"))
        assert [(h.entity.id, h.depth) for h in reader_all] == [("C2", 1), ("C3", 2)]
        # Scope restriction stops at global boundary
        reader_global = await reader_kb.reachable(Ref(type="Concept", id="C1"), scopes=["global"])
        assert [(h.entity.id, h.depth) for h in reader_global] == [("C2", 1)]
        # Starting from unreadable Secret raises PermissionDeniedError
        with pytest.raises(PermissionDeniedError):
            await reader_kb.reachable(Ref(type="Secret", id="S1"))

    # REST GET /reachable/{type}/{id}
    with TestClient(create_app(lambda: KnowledgeService.open(where))) as client:
        tok_op = client.post("/token", data={"username": "op", "password": op_key}).json()["access_token"]
        tok_rd = client.post("/token", data={"username": "reader", "password": reader_key}).json()["access_token"]

        r_op = client.get("/reachable/Concept/C1?types=combines&max_depth=2", headers={"Authorization": f"Bearer {tok_op}"})
        assert r_op.status_code == 200
        assert [(h["entity"]["id"], h["depth"]) for h in r_op.json()] == [("C2", 1), ("C3", 2)]

        r_in = client.get("/reachable/Concept/C3?types=combines&incoming=true", headers={"Authorization": f"Bearer {tok_op}"})
        assert r_in.status_code == 200
        assert [(h["entity"]["id"], h["depth"]) for h in r_in.json()] == [("C2", 1), ("C1", 2)]

        r_rd = client.get("/reachable/Concept/C1?scopes=global", headers={"Authorization": f"Bearer {tok_rd}"})
        assert r_rd.status_code == 200
        assert [(h["entity"]["id"], h["depth"]) for h in r_rd.json()] == [("C2", 1)]
