"""The knowledge service over HTTP (``docs/server.md``, REST-1 to REST-13).
No key and no token is printed here or put in the message of a failed
test."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
from urllib.parse import quote

from rest_data import ORDERS, SHOP, signed_in
from fastapi.testclient import TestClient

from tinderbox.knowledge import Ontology
from tinderbox.rest import create_app
from tinderbox.service import KnowledgeService


def ids(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [one["id"] for one in response.json()]


def test_rest_1_the_ontology_and_one_entity(client: TestClient) -> None:
    assert client.get("/ontology").json()["entity_types"][0]["label"] == "Customer"
    assert Ontology.model_validate(client.get("/ontology").json()) == Ontology.model_validate(SHOP)
    got = client.get("/entities/Order/O-1")
    assert got.status_code == 200 and got.json() == {"type": "Order", "id": "O-1", "properties": ORDERS[0], "scope": "default"}
    missing = client.get("/entities/Order/O-9")
    assert missing.status_code == 404 and missing.json() == {"error": "NotFoundError", "why": "there is no Order 'O-9'"}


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
        assert refused.status_code == 422 and refused.json()["error"] == "SchemaViolationError" and said in refused.json()["why"]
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


def test_rest_8_each_request_is_answered_through_the_scopes_of_its_role_as_they_are_then(client: TestClient, document: Any) -> None:
    owner = dict(client.headers)
    assert client.post("/protocols", json=document).json() == {"protocol": "Refund"}
    for scope in ("Order:read", "Customer:read"):
        assert client.put("/grants", json={"role": "Refund/support", "scope": scope}).status_code == 204
    key = client.post("/principals", json={"name": "desk-agent"}).json()["key"]
    assert client.put("/principals/desk-agent/roles", json={"role": "Refund/support"}).status_code == 204
    desk = signed_in(client, "desk-agent", key)

    assert client.get("/entities/Order/O-1", headers=desk).json()["properties"]["price"] == "89.90"
    assert [one["id"] for one in client.get("/entities/Order?price=gt.100", headers=desk).json()] == ["O-2", "O-3"]
    assert len(client.get("/links", headers=desk).json()) == 4 and len(client.get("/ontology", headers=desk).json()["entity_types"]) == 2
    assert [one["entity"]["type"] for one in client.get("/search?q=muller", headers=desk).json()] == ["Customer", "Customer"]
    # What the role may not do is 403, with the scope that it takes.
    refused = client.put("/entities/Order/O-9", json={"price": "1.00"}, headers=desk)
    assert refused.status_code == 403 and refused.json() == {"error": "PermissionDeniedError", "why": "no scope lets a caller write Order: it takes Order:write"}
    assert client.post("/batch", json=[{"op": "delete", "type": "Order", "id": "O-1"}], headers=desk).status_code == 403
    assert client.get("/grants", headers=desk).json()["why"] == "no scope lets a caller read gate.grants: it takes gate.grants:read"
    assert client.post("/principals", json={"name": "x"}, headers=desk).status_code == 403
    # A grant that is taken is gone from the next request, with the same token.
    assert client.request("DELETE", "/grants", json={"role": "Refund/support", "scope": "Order:read"}, headers=owner).status_code == 204
    assert client.get("/entities/Order/O-1", headers=desk).status_code == 403
    assert client.get("/entities/Customer/C-1", headers=desk).status_code == 200
    # The protocol is forgotten: the token is good, and its role is none.
    assert client.delete("/protocols/Refund", headers=owner).status_code == 204
    gone = client.get("/entities/Customer/C-1", headers=desk)
    assert gone.status_code == 403 and gone.json()["error"] == "RoleRemovedError"


def test_rest_9_signing_in_is_oauth2s_password_form_and_every_other_route_takes_the_token(app: TestClient, owner_key: str, directory: Path) -> None:
    answer = app.post("/token", data={"username": "owner", "password": owner_key})
    said = answer.json()
    assert answer.status_code == 200 and sorted(said) == ["access_token", "expires_in", "role", "token_type"]
    assert said["token_type"] == "bearer" and said["role"] == "owner" and 1790 <= said["expires_in"] <= 1800
    header = {"Authorization": f"Bearer {said['access_token']}"}
    me = app.get("/me", headers=header).json()
    assert (me["principal"], me["role"], me["roles"]) == ("owner", "owner", ["owner"]) and sorted(me) == ["expires", "principal", "role", "roles"]
    # What the role may do to the knowledge base is asked of the knowledge routes.
    assert app.get("/scopes", headers=header).json() == ["*:*", "gate.grants:*", "identity.principals:*", "knowledge.ontology:*"]
    # A wrong key and a name that there is not: 401 in the same words, with the header that OAuth2 asks for.
    for name, wrong in (("owner", "not the key"), ("nobody", owner_key)):
        refused = app.post("/token", data={"username": name, "password": wrong})
        assert refused.status_code == 401 and refused.json() == {"error": "InvalidCredentialsError", "why": "the name or the key is wrong"}
        assert refused.headers["www-authenticate"] == "Bearer"
    # No token, and what is no token: 401 before any route.
    for headers in ({}, {"Authorization": "Bearer not-a-token"}, {"Authorization": "Basic b3duZXI6eA=="}):
        for asked in (app.get("/entities/Order/O-1", headers=headers), app.get("/ontology", headers=headers), app.get("/me", headers=headers), app.get("/grants", headers=headers), app.post("/batch", json=[], headers=headers)):
            assert asked.status_code == 401 and asked.headers["www-authenticate"] == "Bearer"
    # The role is the form's scope: one of several is named, and one that the principal may not act in is 403.
    assert app.put("/principals/owner/roles", json={"role": "auditor"}, headers=header).status_code == 204
    several = app.post("/token", data={"username": "owner", "password": owner_key})
    assert several.status_code == 400 and several.json() == {"error": "RoleRequiredError", "why": "'owner' may act as auditor, owner: say which"}
    assert app.post("/token", data={"username": "owner", "password": owner_key, "scope": "auditor"}).json()["role"] == "auditor"
    assert app.post("/token", data={"username": "owner", "password": owner_key, "scope": "auditor owner"}).status_code == 400
    unbound = app.post("/token", data={"username": "owner", "password": owner_key, "scope": "Refund/support"})
    assert unbound.status_code == 403 and unbound.json()["error"] == "RoleNotBoundError"
    assert app.post("/token", data={"username": "owner"}).status_code == 422
    # The token is signed with the secret of the directory: another app over the same directory reads it.
    with TestClient(create_app(lambda: KnowledgeService.open(directory))) as other:
        assert other.get("/me", headers=header).json()["principal"] == "owner"


def test_rest_10_the_administration_over_http(client: TestClient, document: Any) -> None:
    # Roles and grants.
    assert client.get("/roles").json() == [] and client.post("/protocols", json=document).status_code == 201
    assert client.get("/roles").json() == ["Refund/carrier", "Refund/customer", "Refund/finance", "Refund/payments", "Refund/support"]
    unshown = copy.deepcopy(document)
    unshown["head"]["verdicts"] = []
    refused = client.post("/protocols", json=unshown)
    assert refused.status_code == 422 and refused.json()["error"] == "RuleBroken" and "is not shown safe" in refused.json()["why"]
    assert client.put("/grants", json={"role": "Refund/support", "scope": "Order:read"}).status_code == 204
    assert client.get("/grants").json()["Refund/support"] == ["Order:read"]
    for given, status, error in (
        ({"role": "Refund/clerk", "scope": "Order:read"}, 404, "UnknownRoleError"),
        ({"role": "Refund/support", "scope": "Ordr:read"}, 422, "UnknownNounError"),
        ({"role": "Refund/support", "scope": "Order"}, 422, "InvalidScopeError"),
        ({"role": " ", "scope": "Order:read"}, 422, "ValueError"),
    ):
        answer = client.put("/grants", json=given)
        assert (answer.status_code, answer.json()["error"]) == (status, error)
    # Principals: the key comes back once, and is not in the list.
    made = client.post("/principals", json={"name": "desk-agent"})
    assert made.status_code == 201 and sorted(made.json()) == ["key", "name"] and len(made.json()["key"]) >= 43
    assert client.post("/principals", json={"name": "desk-agent"}).status_code == 409
    assert client.post("/principals", json={"name": "person", "key": "correct horse battery staple"}).json()["key"] == "correct horse battery staple"
    assert client.put("/principals/desk-agent/roles", json={"role": "Refund/support"}).status_code == 204
    assert client.put("/principals/desk-agent/roles", json={"role": "Refund/clerk"}).status_code == 404
    assert client.put("/principals/nobody/roles", json={"role": "Refund/support"}).json()["error"] == "UnknownPrincipalError"
    listed = client.get("/principals").json()
    assert listed == [{"name": "desk-agent", "roles": ["Refund/support"]}, {"name": "owner", "roles": ["owner"]}, {"name": "person", "roles": []}]
    # Another key ends the tokens of the old one.
    desk = signed_in(client, "desk-agent", made.json()["key"])
    assert client.get("/me", headers=desk).status_code == 200
    new = client.post("/principals/desk-agent/key").json()["key"]
    assert new != made.json()["key"] and client.get("/me", headers=desk).status_code == 401
    assert client.post("/principals/person/key", json={"key": "another one entirely"}).json()["key"] == "another one entirely"
    desk = signed_in(client, "desk-agent", new)
    assert client.request("DELETE", "/principals/desk-agent/roles", json={"role": "Refund/support"}).status_code == 204
    assert client.get("/me", headers=desk).status_code == 401
    assert client.delete("/principals/person").status_code == 204 and client.delete("/principals/person").status_code == 404
    # The ontology: replaced when what is there fits, and 422 with each misfit when it does not.
    narrower = copy.deepcopy(SHOP)
    narrower["entity_types"][1]["properties"] = [one for one in narrower["entity_types"][1]["properties"] if one["name"] != "note"]
    unfit = client.put("/ontology", json=narrower)
    assert unfit.status_code == 422 and unfit.json()["error"] == "OntologyMigrationError" and unfit.json()["misfits"][0] == "Order 'O-1': 'note' is not a property of 'Order'"
    wider = copy.deepcopy(SHOP)
    wider["entity_types"].append({"label": "Ticket", "properties": [{"name": "ticket_id", "identity": True}]})
    assert client.put("/ontology", json=wider).status_code == 204
    assert Ontology.model_validate(client.get("/ontology").json()) == Ontology.model_validate(wider)
    assert client.put("/grants", json={"role": "Refund/support", "scope": "Ticket:read"}).status_code == 204
    assert client.put("/ontology", json=SHOP).status_code == 204
    assert client.get("/grants/stale").json() == [{"role": "Refund/support", "scope": "Ticket:read"}]
    assert client.put("/ontology", json={"entity_types": [], "pole_type": "x"}).status_code == 422


def test_rest_11_the_api_says_what_it_is_and_no_route_but_the_sign_in_is_open(app: TestClient) -> None:
    spec = app.get("/openapi.json").json()
    assert spec["components"]["securitySchemes"] == {
        "OAuth2PasswordBearer": {"type": "oauth2", "description": "A token from `POST /token`, for one role of a principal.", "flows": {"password": {"scopes": {}, "tokenUrl": "token"}}}
    }
    open_routes = sorted(f"{method.upper()} {path}" for path, item in spec["paths"].items() for method, said in item.items() if said.get("security") != [{"OAuth2PasswordBearer": []}])
    assert open_routes == ["POST /token"]
    assert len(spec["paths"]) == 24 and spec["info"]["title"] == "Tinderbox knowledge server"
    # Each body and answer is a model with a name.
    for name in ("Entity", "EntityVersion", "Link", "SearchHit", "Ontology", "Put", "Patch", "Grant", "CreatedPrincipalResponse", "TokenResponse", "Me", "PrincipalResponse"):
        assert name in spec["components"]["schemas"], name
    assert spec["paths"]["/entities/{type}/{id}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Entity"}
    assert "Requires `gate.grants:write`" in spec["paths"]["/grants"]["put"]["description"]


def test_rest_12_the_service_is_opened_when_the_app_starts_and_closed_when_it_ends(directory: Path, owner_key: str) -> None:
    made: list[KnowledgeService] = []

    def make() -> KnowledgeService:
        made.append(KnowledgeService.open(directory))
        return made[-1]

    app = create_app(make)
    # Nothing is opened when the app is made.
    assert made == []
    with TestClient(app) as client:
        assert len(made) == 1 and client.get("/me", headers=signed_in(client, "owner", owner_key)).status_code == 200
        # The app has the service's identity and its gate, for whatever route asks who is calling and what its role holds.
        assert app.state.identity is made[0].identity and app.state.gate is made[0].gate
    # Its stores are closed with it.
    try:
        made[0].knowledge.store.refs()
    except Exception as error:
        assert "closed" in str(error)
    else:
        raise AssertionError("the store is open after the app ended")


def test_rest_13_the_id_of_one_entity_is_the_rest_of_the_path(client: TestClient) -> None:
    for id in ("docs/server.md:3", "a/b/c", "a//b", "/a", "a/", "50% off/a?b#c", "é/ü"):
        path = f"/entities/Order/{quote(id, safe='')}"
        made = client.put(path, json={"price": "1.00"})
        assert made.status_code == 200 and made.json() == {"type": "Order", "id": id, "properties": {"order_id": id, "price": "1.00"}, "scope": "default"}
        assert client.get(path).json()["id"] == id
        assert client.patch(path, json={"note": "kept"}).json()["properties"]["note"] == "kept"
        assert ids(client.get("/entities/Order", params={"order_id": f'in.("{id}")'})) == [id]
        assert client.delete(path).status_code == 204
        # Gone, in the words of the surface: the route was found, the entity was not.
        missing = client.get(path)
        assert missing.status_code == 404 and missing.json() == {"error": "NotFoundError", "why": f"there is no Order '{id}'"}
    # The body still cannot name another entity than the path.
    refused = client.put("/entities/Order/a%2Fb", json={"order_id": "a/c", "price": "1.00"})
    assert refused.status_code == 422 and "the 'order_id' of the body is not the 'a/b' of the path" in refused.json()["why"]
    # The list is the path with nothing after the type; a slash at its end is the empty id.
    assert ids(client.get("/entities/Order")) == ["O-1", "O-2", "O-3", "O-4"]
    assert client.get("/entities/Order/").json() == {"error": "NotFoundError", "why": "there is no Order ''"}
