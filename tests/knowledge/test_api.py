"""The knowledge base over HTTP (``docs/knowledge.md``, REST-1 to REST-8)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import CUSTOMERS, ORDERS, PLACED, SHOP
from fastapi import Request
from fastapi.testclient import TestClient

from tinderbox.knowledge import KnowledgeBase, Ontology, SqliteStore
from tinderbox.knowledge.api import create_app


@pytest.fixture
def client(tmp_path: Any, ontology: Ontology):  # type: ignore[no-untyped-def]
    """A client of an app over a knowledge base with the shop in it, which
    is written through the app."""
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        knowledge = KnowledgeBase(ontology, store)
        with TestClient(create_app(lambda request: knowledge)) as made:
            changes: list[dict[str, Any]] = [{"op": "put", "type": "Customer", "properties": one} for one in CUSTOMERS]
            changes += [{"op": "put", "type": "Order", "properties": one} for one in ORDERS]
            changes += [{"op": "link", "source": {"type": "Order", "id": name}, "type": "placed_by", "target": {"type": "Customer", "id": by}} for name, by in PLACED.items()]
            assert made.post("/batch", json=changes).status_code == 204
            yield made


def ids(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [one["id"] for one in response.json()]


def test_rest_1_the_ontology_and_one_entity(client: TestClient) -> None:
    assert client.get("/ontology").json()["entity_types"][0]["label"] == "Customer"
    assert Ontology.model_validate(client.get("/ontology").json()) == Ontology.model_validate(SHOP)
    got = client.get("/entities/Order/O-1")
    assert got.status_code == 200 and got.json() == {"type": "Order", "id": "O-1", "properties": ORDERS[0]}
    missing = client.get("/entities/Order/O-9")
    assert missing.status_code == 404 and missing.json() == {"error": "NotFound", "why": "there is no Order 'O-9'"}


def test_rest_2_a_list_is_asked_for_in_postgrests_syntax(client: TestClient) -> None:
    assert ids(client.get("/entities/Order")) == ["O-1", "O-2", "O-3", "O-4"]
    assert ids(client.get("/entities/Order?price=gt.100&order=price.desc")) == ["O-2", "O-3"]
    assert ids(client.get("/entities/Order", params={"or": "(paid.is.false,placed_on.lt.2026-10-01)", "limit": "1", "offset": "1"})) == ["O-3"]
    # What a PostgREST client sends when it is told nothing else.
    assert ids(client.get("/entities/Order?select=*&order_id=eq.O-4")) == ["O-4"]
    assert client.get("/entities/Order?select=price&order_id=eq.O-4").json()[0]["properties"] == {"price": "9.50"}
    for query, said in (("price=100", "Missing operator"), ("colour=eq.red", "'colour' is not a property of 'Order'"), ("limit=500", "limit must be between 1 and 100")):
        refused = client.get(f"/entities/Order?{query}")
        assert refused.status_code == 400 and said in refused.json()["why"]
    assert client.get("/entities/Shop").status_code == 400


def test_rest_3_put_replaces_patch_sets_and_delete_removes(client: TestClient) -> None:
    made = client.put("/entities/Order/O-5", json={"price": "12.00", "note": "Socks"})
    assert made.status_code == 200 and made.json()["properties"] == {"order_id": "O-5", "price": "12.00", "note": "Socks"}
    assert client.put("/entities/Order/O-5", json={"order_id": "O-5", "price": "13.00"}).json()["properties"] == {"order_id": "O-5", "price": "13.00"}
    assert client.patch("/entities/Order/O-5", json={"paid": True, "price": "14.00"}).json()["properties"] == {"order_id": "O-5", "price": "14.00", "paid": True}
    assert client.patch("/entities/Order/O-9", json={"paid": True}).status_code == 404
    assert client.delete("/entities/Order/O-5").status_code == 204 and client.get("/entities/Order/O-5").status_code == 404
    assert client.delete("/entities/Order/O-5").status_code == 404


def test_rest_4_a_write_that_does_not_fit_the_ontology_is_422_with_what_is_wrong(client: TestClient) -> None:
    for body, said in (
        ({"note": "no price"}, "a Order has 'price'"),
        ({"price": "cheap"}, "'Order.price' is a decimal"),
        ({"price": "1.00", "colour": "red"}, "'colour' is not a property of 'Order'"),
        ({"order_id": "O-7", "price": "1.00"}, "the 'order_id' of the body is not the 'O-6' of the path"),
    ):
        refused = client.put("/entities/Order/O-6", json=body)
        assert refused.status_code == 422 and refused.json()["error"] == "Unfit" and said in refused.json()["why"]
    assert client.get("/entities/Order/O-6").status_code == 404
    assert client.put("/entities/Shop/S-1", json={}).status_code == 422


def test_rest_5_links_by_their_type_and_either_end(client: TestClient) -> None:
    by_hans = client.get("/links", params={"target_type": "Customer", "target_id": "C-1", "type": "placed_by"}).json()
    assert [one["source"]["id"] for one in by_hans] == ["O-1", "O-2"]
    assert len(client.get("/links").json()) == 4 and len(client.get("/links?source_type=Order&source_id=O-3").json()) == 1
    link = {"source": {"type": "Customer", "id": "C-1"}, "type": "referred", "target": {"type": "Customer", "id": "C-2"}}
    assert client.put("/links", json=link).status_code == 204 and len(client.get("/links?type=referred").json()) == 1
    assert client.request("DELETE", "/links", json=link).status_code == 204 and client.get("/links?type=referred").json() == []
    assert client.put("/links", json={**link, "type": "owns"}).status_code == 422
    assert client.put("/links", json={**link, "target": {"type": "Customer", "id": "C-9"}}).status_code == 404
    half = client.get("/links?source_type=Order")
    assert half.status_code == 422 and "'source_type' and 'source_id'" in half.json()["why"]


def test_rest_6_the_search_gives_entities_with_their_scores_the_best_first(client: TestClient) -> None:
    found = client.get("/search", params={"q": "meuller", "least": "0.3"}).json()
    assert [(one["entity"]["id"], round(one["score"], 2)) for one in found] == [("C-1", 0.6), ("C-2", 0.4)]
    assert [one["entity"]["id"] for one in client.get("/search?q=runner&type=Order").json()] == ["O-1"]
    assert client.get("/search?q=ab").status_code == 422 and client.get("/search?q=runner&limit=0").status_code == 422


def test_rest_7_a_batch_is_made_whole_or_not_at_all(client: TestClient) -> None:
    changes = [{"op": "put", "type": "Order", "properties": {"order_id": "O-8", "price": "1.00"}}, {"op": "delete", "type": "Order", "id": "O-9"}]
    assert client.post("/batch", json=changes).status_code == 404 and client.get("/entities/Order/O-8").status_code == 404
    assert client.post("/batch", json=[{"op": "rename", "type": "Order"}]).status_code == 422
    assert client.post("/batch", json=[changes[0], {"op": "patch", "type": "Order", "id": "O-8", "properties": {"paid": True}}]).status_code == 204
    assert client.get("/entities/Order/O-8").json()["properties"]["paid"] is True


def test_rest_8_each_request_is_answered_by_the_knowledge_that_the_view_gives_for_it(tmp_path: Any, ontology: Ontology) -> None:
    class ReadOnly:
        """What stands in front of a knowledge base: the same reads, and no write."""

        def __init__(self, inner: KnowledgeBase) -> None:
            self.inner, self.ontology = inner, inner.ontology

        def __getattr__(self, name: str) -> Any:
            if name in ("get", "find", "search", "links", "neighbours"):
                return getattr(self.inner, name)
            raise PermissionError(f"this caller may not {name}")

    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        knowledge = KnowledgeBase(ontology, store)
        seen: list[str] = []

        async def view(request: Request) -> Any:
            # The deployment tells one caller from another here; this one by a header.
            who = request.headers.get("x-caller")
            seen.append(str(who))
            if who is None:
                raise PermissionError("no caller")
            return knowledge if who == "writer" else ReadOnly(knowledge)

        with TestClient(create_app(view)) as client:
            assert client.put("/entities/Order/O-1", json={"price": "5.00"}, headers={"x-caller": "writer"}).status_code == 200
            assert client.get("/entities/Order/O-1", headers={"x-caller": "reader"}).json()["properties"]["price"] == "5.00"
            refused = client.put("/entities/Order/O-2", json={"price": "5.00"}, headers={"x-caller": "reader"})
            assert refused.status_code == 403 and refused.json() == {"error": "PermissionError", "why": "this caller may not put"}
            assert client.get("/entities/Order/O-1").status_code == 403
            assert seen == ["writer", "reader", "reader", "None"]
