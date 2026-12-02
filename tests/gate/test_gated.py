"""A knowledge base behind some scopes (``docs/gate.md``, VIEW-1 to VIEW-9).

The knowledge base behind is a real one: the gate's code imports nothing
of it, and these tests put the two together as a deployment does.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from tinderbox.gate import Gate, Gated, Refused, Scopes, UnknownRole
from tinderbox.knowledge import Delete, Join, Knowledge, KnowledgeBase, NotFound, Part, Patch, Put, Ref, parse_query_params
from tinderbox.knowledge.api import create_app


def ref(type: str, id: str) -> Ref:
    return Ref(type=type, id=id)


def seen(shop: KnowledgeBase, *scopes: str) -> Gated:
    return Gated(shop, Scopes(scopes))


def names(found: Any) -> list[str]:
    return [one.id for one in found]


async def test_view_1_a_read_takes_the_scope_to_read_its_type_and_is_refused_before_the_knowledge_base_is_asked(shop: KnowledgeBase) -> None:
    orders = seen(shop, "Order:read")
    assert (await orders.get("Order", "O-1")).properties["price"] == "89.90"
    for asked in (orders.get("Customer", "C-1"), orders.find("Customer"), orders.search("muller", type="Customer")):
        with pytest.raises(Refused, match="no scope lets a caller read Customer: it takes Customer:read") as refused:
            await asked
        assert isinstance(refused.value, PermissionError) and (refused.value.verb, refused.value.noun) == ("read", "Customer")
    # Who may not read a type does not learn which of its entities there are.
    with pytest.raises(Refused):
        await orders.get("Customer", "C-9")
    with pytest.raises(NotFound):
        await orders.get("Order", "O-9")
    # With no scope, nothing is read; to write is not to read.
    for nothing in (seen(shop), seen(shop, "Order:write")):
        with pytest.raises(Refused):
            await nothing.get("Order", "O-1")


async def test_view_2_what_the_scopes_allow_is_answered_as_the_knowledge_base_answers_it(shop: KnowledgeBase) -> None:
    gated = seen(shop, "Order:read", "Customer:read")
    query = parse_query_params({"price": "gt.10", "select": "price"})
    assert await gated.get("Order", "O-2") == await shop.get("Order", "O-2")
    assert await gated.find("Order", query) == await shop.find("Order", query) and names(await gated.find("Order")) == ["O-1", "O-2"]
    assert await gated.search("muller", type="Customer") == await shop.search("muller", type="Customer")
    assert gated.ontology is shop.ontology
    # A view is asked as a knowledge base is.
    as_knowledge: Knowledge = gated
    assert names(await as_knowledge.find("Customer")) == ["C-1", "C-2"]


async def test_view_3_a_search_of_no_type_is_of_the_types_that_may_be_read(shop: KnowledgeBase) -> None:
    whole = [(one.entity.type, one.entity.id, one.score) for one in await shop.search("muller")]
    assert whole == [("Customer", "C-1", 1.0), ("Order", "O-2", 1.0), ("Ticket", "T-1", 1.0), ("Customer", "C-2", 0.5)]

    def of(found: Any) -> list[tuple[str, str, float]]:
        return [(one.entity.type, one.entity.id, one.score) for one in found]

    some = seen(shop, "Customer:read", "Ticket:read")
    # The order of a search, without what may not be read.
    assert of(await some.search("muller")) == [("Customer", "C-1", 1.0), ("Ticket", "T-1", 1.0), ("Customer", "C-2", 0.5)]
    assert of(await some.search("muller", limit=2)) == [("Customer", "C-1", 1.0), ("Ticket", "T-1", 1.0)]
    assert of(await some.search("muller", least=0.9)) == [("Customer", "C-1", 1.0), ("Ticket", "T-1", 1.0)]
    assert of(await seen(shop, "*:read").search("muller")) == whole
    assert await seen(shop).search("muller") == [] and await seen(shop, "*:write").search("muller") == []


async def test_view_4_a_link_is_seen_by_who_may_read_both_of_its_ends(shop: KnowledgeBase) -> None:
    both = seen(shop, "Order:read", "Customer:read")
    placed = [(link.source.id, link.type, link.target.id) for link in await both.links()]
    # The ticket's link is not seen: a ticket may not be read.
    assert placed == [("O-1", "placed_by", "C-1"), ("O-2", "placed_by", "C-2")]
    assert len(await shop.links()) == 3
    assert names(await both.neighbours(ref("Order", "O-1"), "placed_by")) == ["C-1"]
    assert names(await both.neighbours(ref("Customer", "C-2"), "placed_by", incoming=True)) == ["O-2"]
    # An end that is named and may not be read is refused.
    for asked in (both.links(source=ref("Ticket", "T-1")), both.links(type="about", target=ref("Ticket", "T-1")), both.neighbours(ref("Ticket", "T-1"), "about")):
        with pytest.raises(Refused, match="Ticket:read"):
            await asked
    # With one end only, there is no link to see and no neighbour.
    orders = seen(shop, "Order:read")
    assert await orders.links() == [] and await orders.links(source=ref("Order", "O-1")) == []
    assert await orders.neighbours(ref("Order", "O-1"), "placed_by") == []
    assert names(await orders.neighbours(ref("Order", "O-2"), "about", incoming=True)) == []


async def test_view_5_a_write_takes_the_scope_to_write_its_type_and_gives_no_read(shop: KnowledgeBase) -> None:
    reader = seen(shop, "Order:read")
    for asked in (reader.put("Order", {"order_id": "O-3", "price": "1.00"}), reader.patch("Order", "O-1", {"note": "x"}), reader.delete("Order", "O-1")):
        with pytest.raises(Refused, match="no scope lets a caller write Order: it takes Order:write"):
            await asked
    writer = seen(shop, "Order:write")
    # What comes back from a put is what was written.
    made = await writer.put("Order", {"order_id": "O-3", "price": "1.00"})
    assert made.properties == {"order_id": "O-3", "price": "1.00"}
    with pytest.raises(Refused, match="Order:read"):
        await writer.get("Order", "O-3")
    # A patch gives the whole entity back, so it takes both; refused, it writes nothing.
    with pytest.raises(Refused, match="Order:read"):
        await writer.patch("Order", "O-1", {"note": "changed"})
    assert (await shop.get("Order", "O-1")).properties["note"] == "Trail Runner shoes"
    # In a batch nothing comes back, and the write alone is enough.
    await writer.apply([Patch(type="Order", id="O-1", properties={"note": "changed"})])
    assert (await shop.get("Order", "O-1")).properties["note"] == "changed"
    await writer.delete("Order", "O-3")
    with pytest.raises(NotFound):
        await shop.get("Order", "O-3")
    owner = seen(shop, "Order:*")
    assert (await owner.patch("Order", "O-1", {"note": None})).properties == {"order_id": "O-1", "price": "89.90"}


async def test_view_6_a_link_is_written_by_who_may_write_its_source_and_read_its_target(shop: KnowledgeBase) -> None:
    desk = seen(shop, "Ticket:write", "Order:read")
    await desk.link(ref("Ticket", "T-1"), "about", ref("Order", "O-1"))
    assert len(await shop.links(source=ref("Ticket", "T-1"))) == 2
    await desk.unlink(ref("Ticket", "T-1"), "about", ref("Order", "O-1"))
    await desk.apply([Join(source=ref("Ticket", "T-1"), type="about", target=ref("Order", "O-1")), Part(source=ref("Ticket", "T-1"), type="about", target=ref("Order", "O-1"))])
    assert len(await shop.links(source=ref("Ticket", "T-1"))) == 1
    # The link is its source's: to write the target is neither needed nor enough.
    for scopes, takes in ((["Ticket:write"], "Order:read"), (["Ticket:read", "Order:*"], "Ticket:write")):
        other = seen(shop, *scopes)
        for asked in (other.link(ref("Ticket", "T-1"), "about", ref("Order", "O-1")), other.unlink(ref("Ticket", "T-1"), "about", ref("Order", "O-2"))):
            with pytest.raises(Refused, match=takes):
                await asked
    assert len(await shop.links(source=ref("Ticket", "T-1"))) == 1


async def test_view_7_a_batch_with_one_change_that_is_refused_is_refused_whole(shop: KnowledgeBase) -> None:
    writer = seen(shop, "Order:write")
    with pytest.raises(Refused, match="Customer:write"):
        await writer.apply([Put(type="Order", properties={"order_id": "O-3", "price": "1.00"}), Delete(type="Customer", id="C-1")])
    with pytest.raises(Refused, match="Customer:read"):
        await writer.apply([Put(type="Order", properties={"order_id": "O-3", "price": "1.00"}), Join(source=ref("Order", "O-3"), type="placed_by", target=ref("Customer", "C-1"))])
    with pytest.raises(NotFound):
        await shop.get("Order", "O-3")
    with pytest.raises(TypeError, match="is not a change"):
        await writer.apply([Put(type="Order", properties={"order_id": "O-3", "price": "1.00"}), Ref(type="Order", id="O-3").model_copy(update={"op": "drop"})])  # type: ignore[list-item]
    assert names(await shop.find("Order")) == ["O-1", "O-2"]


async def test_view_8_a_view_has_the_scopes_that_it_was_made_with(shop: KnowledgeBase, gate: Gate) -> None:
    await gate.grant("Refund/support", "Order:read")
    first = Gated(shop, await gate.scopes("Refund/support"))
    assert names(await first.find("Order")) == ["O-1", "O-2"]
    await gate.revoke("Refund/support", "Order:read")
    # The view that was made keeps what it had; the next one has what the gate has now.
    assert names(await first.find("Order")) == ["O-1", "O-2"]
    with pytest.raises(Refused):
        await Gated(shop, await gate.scopes("Refund/support")).find("Order")
    # A role with no grant is allowed nothing.
    with pytest.raises(Refused):
        await Gated(shop, await gate.scopes("Refund/customer")).get("Order", "O-1")


async def test_view_9_over_http_each_request_is_answered_through_the_scopes_of_its_role(shop: KnowledgeBase, gate: Gate) -> None:
    await gate.grant("Refund/support", "Order:read")
    await gate.grant("Refund/support", "Customer:read")
    await gate.grant("loader", "*:write")

    async def view(request: Request) -> Knowledge:
        # In a deployment an outer layer says who is asking and in which role.  Here a header stands for it.
        try:
            return Gated(shop, await gate.scopes(request.headers.get("x-role", "")))
        except (UnknownRole, ValueError) as error:
            raise PermissionError(str(error)) from error

    def support(extra: str = "Refund/support") -> dict[str, str]:
        return {"x-role": extra}

    with TestClient(create_app(view)) as client:
        assert client.get("/entities/Order/O-1", headers=support()).json()["properties"]["price"] == "89.90"
        assert [one["id"] for one in client.get("/entities/Order?price=gt.10", headers=support()).json()] == ["O-1"]
        found = client.get("/search?q=muller", headers=support()).json()
        assert [(one["entity"]["type"], one["entity"]["id"]) for one in found] == [("Customer", "C-1"), ("Order", "O-2"), ("Customer", "C-2")]
        assert len(client.get("/links", headers=support()).json()) == 2
        assert len(client.get("/ontology", headers=support()).json()["entity_types"]) == 3

        refused = client.get("/entities/Ticket/T-1", headers=support())
        assert refused.status_code == 403 and refused.json() == {"error": "Refused", "why": "no scope lets a caller read Ticket: it takes Ticket:read"}
        assert client.put("/entities/Order/O-3", json={"price": "1.00"}, headers=support()).status_code == 403
        # A role with no grant, a role that there is not, and no role.
        assert client.get("/entities/Order/O-1", headers=support("Refund/customer")).status_code == 403
        assert client.get("/entities/Order/O-1", headers=support("Refund/clerk")).json()["error"] == "PermissionError"
        assert client.get("/entities/Order/O-1").status_code == 403

        # A name outside any protocol: it writes, and reads nothing.
        batch = [{"op": "put", "type": "Order", "properties": {"order_id": "O-3", "price": "1.00"}}]
        assert client.post("/batch", json=batch, headers=support("loader")).status_code == 204
        assert client.get("/entities/Order/O-3", headers=support("loader")).status_code == 403
        assert client.put("/entities/Order/O-4", json={"price": "2.00"}, headers=support("loader")).status_code == 200
        assert client.patch("/entities/Order/O-4", json={"note": "x"}, headers=support("loader")).status_code == 403
    assert [one.id for one in await shop.find("Order")] == ["O-1", "O-2", "O-3", "O-4"]
