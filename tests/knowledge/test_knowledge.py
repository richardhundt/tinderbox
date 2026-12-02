"""The knowledge base (``docs/knowledge.md``): the ontology (ONT-1 to
ONT-4), entities and links (KB-1 to KB-9), lists in PostgREST's syntax
(FIND-1 to FIND-8) and the search (SEARCH-1 to SEARCH-6)."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from conftest import SHOP, customer, order
from pydantic import ValidationError

from tinderbox.knowledge import (
    Delete,
    Join,
    KnowledgeBase,
    NotFound,
    Ontology,
    Part,
    Patch,
    Put,
    QueryParseError,
    QueryValidationError,
    Ref,
    Unfit,
    fold,
    parse_query_params,
)


def changed(**changes: Any) -> dict[str, Any]:
    shop = copy.deepcopy(SHOP)
    shop.update(changes)
    return shop


# -- the ontology ----------------------------------------------------------------------


def test_ont_1_the_ontology_has_the_shape_of_the_platform_and_a_member_that_is_not_known_is_refused(ontology: Ontology) -> None:
    assert [one.label for one in ontology.entity_types] == ["Customer", "Order"]
    assert ontology.entity_type("Order").identity.name == "order_id" and ontology.entity_type("Order").named("price").type == "decimal"  # type: ignore[union-attr]
    assert ontology.joins("Order", "placed_by", "Customer") and not ontology.joins("Customer", "placed_by", "Order")
    assert Ontology.model_validate(ontology.model_dump()) == ontology
    for shop in (
        changed(kinds={}),
        changed(entity_types=[{"label": "Order", "pole_type": "OBJECT", "properties": [{"name": "order_id", "identity": True}]}]),
        changed(entity_types=[{"label": "Order", "properties": [{"name": "order_id", "identity": True, "value_type": "string"}]}]),
        changed(relationships=[{"name": "placed_by", "from": "Order", "to": "Customer"}]),
    ):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            Ontology.model_validate(shop)


def test_ont_2_an_entity_type_names_one_property_as_its_identity_and_each_type_is_one_that_there_is() -> None:
    def one_type(*properties: dict[str, Any]) -> dict[str, Any]:
        return {"entity_types": [{"label": "Order", "properties": list(properties)}]}

    for shop, said in (
        (one_type({"name": "order_id"}), "names 0 properties as its identity"),
        (one_type({"name": "a", "identity": True}, {"name": "b", "identity": True}), "names 2 properties as its identity"),
        (one_type({"name": "price", "type": "decimal", "identity": True}), "is the identity, so it is a string or an integer"),
        (one_type({"name": "order_id", "identity": True}, {"name": "tier", "type": "Tier"}), "has the type 'Tier', which is no type and no enumeration"),
        (one_type({"name": "order_id", "identity": True}, {"name": "order_id"}), "has the property 'order_id' twice"),
        (changed(relationships=[{"type": "placed_by", "source": "Order", "target": "Shop"}]), "names the entity type 'Shop', which is not there"),
        (changed(entity_types=SHOP["entity_types"] * 2), "the entity type 'Customer' is there twice"),
    ):
        with pytest.raises(ValidationError, match=said):
            Ontology.model_validate(shop)


def test_ont_3_a_value_has_the_normal_form_of_its_type_and_what_it_is_compared_by(ontology: Ontology) -> None:
    def cell(name: str, value: Any, of: str = "Order") -> tuple[Any, str | None, float | None]:
        made = ontology.cell(of, ontology.entity_type(of).named(name), value)  # type: ignore[arg-type]
        return made.value, made.text, made.number

    assert cell("note", "Laces") == ("Laces", "Laces", None)
    assert cell("items", 3) == (3, None, 3.0) and cell("weight", 2) == (2.0, None, 2.0)
    # A decimal keeps its digits and is compared as a number.
    assert cell("price", "89.90") == ("89.90", None, 89.9) and cell("price", 7) == ("7", None, 7.0)
    assert cell("paid", True) == (True, None, 1.0) and cell("placed_on", "2026-10-01") == ("2026-10-01", "2026-10-01", None)
    # A datetime is an instant: its normal form is in UTC, so that text compares as time.
    assert cell("since", "2024-03-01T09:00:00+01:00", "Customer")[0] == "2024-03-01T08:00:00.000000Z"
    assert cell("tier", "gold", "Customer") == ("gold", "gold", None)
    assert cell("extra", {"a": [1, 2]}) == ({"a": [1, 2]}, None, None)


def test_ont_4_a_value_that_is_not_of_its_type_is_unfit(ontology: Ontology) -> None:
    for name, value, of in (
        ("note", 5, "Order"), ("items", "3", "Order"), ("items", True, "Order"), ("items", 1.5, "Order"), ("weight", "heavy", "Order"),
        ("price", 89.9, "Order"), ("price", "89,90", "Order"), ("paid", 1, "Order"), ("placed_on", "1 October", "Order"),
        ("since", "2024-03-01T09:00:00", "Customer"), ("tier", "silver", "Customer"),
    ):  # fmt: skip
        with pytest.raises(Unfit, match=f"'{of}.{name}'"):
            ontology.cell(of, ontology.entity_type(of).named(name), value)  # type: ignore[arg-type]
    with pytest.raises(Unfit, match="'Shop' is not an entity type"):
        ontology.entity_type("Shop")


# -- entities and links ----------------------------------------------------------------


async def test_kb_1_an_entity_is_put_and_got_with_each_value_in_its_normal_form(empty: KnowledgeBase) -> None:
    made = await empty.put("Customer", {"customer_id": "C-1", "name": "Hans Müller", "since": "2024-03-01T09:00:00+01:00"})
    assert made.model_dump() == {"type": "Customer", "id": "C-1", "properties": {"customer_id": "C-1", "name": "Hans Müller", "since": "2024-03-01T08:00:00.000000Z"}}
    assert await empty.get("Customer", "C-1") == made and made.ref == customer("C-1")
    with pytest.raises(NotFound, match="there is no Customer 'C-9'"):
        await empty.get("Customer", "C-9")
    with pytest.raises(Unfit):
        await empty.get("Shop", "S-1")


async def test_kb_2_a_put_replaces_each_property_and_a_patch_sets_some(shop: KnowledgeBase) -> None:
    replaced = await shop.put("Order", {"order_id": "O-1", "price": "95.00"})
    assert replaced.properties == {"order_id": "O-1", "price": "95.00"}
    patched = await shop.patch("Order", "O-1", {"note": "Laces", "paid": True})
    assert patched.properties == {"order_id": "O-1", "price": "95.00", "note": "Laces", "paid": True}
    # ``None`` unsets a property.
    assert (await shop.patch("Order", "O-1", {"note": None})).properties == {"order_id": "O-1", "price": "95.00", "paid": True}
    with pytest.raises(NotFound):
        await shop.patch("Order", "O-9", {"note": "x"})
    with pytest.raises(Unfit, match="the identity of Order 'O-1' does not change"):
        await shop.patch("Order", "O-1", {"order_id": "O-7"})
    with pytest.raises(Unfit, match="a Order has 'price'"):
        await shop.patch("Order", "O-1", {"price": None})


async def test_kb_3_a_write_that_does_not_fit_the_ontology_is_unfit_and_nothing_is_written(empty: KnowledgeBase) -> None:
    for properties, said in (
        ({"order_id": "O-1"}, "a Order has 'price'"),
        ({"price": "1.00"}, "a Order has 'order_id'"),
        ({"order_id": "O-1", "price": "1.00", "colour": "red"}, "'colour' is not a property of 'Order'"),
        ({"order_id": "O-1", "price": "cheap"}, "'Order.price' is a decimal"),
    ):
        with pytest.raises(Unfit, match=said):
            await empty.put("Order", properties)  # type: ignore[arg-type]
    with pytest.raises(Unfit, match="'Shop' is not an entity type"):
        await empty.put("Shop", {"id": "S"})
    assert await empty.find("Order") == []


async def test_kb_4_a_link_joins_two_entities_that_are_there_by_a_relationship_of_the_ontology(shop: KnowledgeBase) -> None:
    assert [link.target.id for link in await shop.links(source=order("O-1"))] == ["C-1"]
    assert [link.source.id for link in await shop.links(target=customer("C-1"), type="placed_by")] == ["O-1", "O-2"]
    await shop.link(order("O-1"), "placed_by", customer("C-1"))  # the same link again is one link
    assert len(await shop.links(type="placed_by")) == 4
    with pytest.raises(Unfit, match="no relationship 'placed_by' joins a Customer to a Order"):
        await shop.link(customer("C-1"), "placed_by", order("O-1"))
    with pytest.raises(Unfit, match="no relationship 'owns'"):
        await shop.link(order("O-1"), "owns", customer("C-1"))
    with pytest.raises(NotFound, match="there is no Customer 'C-9'"):
        await shop.link(order("O-1"), "placed_by", customer("C-9"))
    await shop.unlink(order("O-1"), "placed_by", customer("C-1"))
    await shop.unlink(order("O-1"), "placed_by", customer("C-1"))  # one that is not there is no error
    assert [link.source.id for link in await shop.links(target=customer("C-1"))] == ["O-2"]


async def test_kb_5_the_neighbours_of_an_entity_are_one_link_away_in_either_direction(shop: KnowledgeBase) -> None:
    assert [one.properties["name"] for one in await shop.neighbours(order("O-1"), "placed_by")] == ["Hans Müller"]
    assert [one.id for one in await shop.neighbours(customer("C-1"), "placed_by", incoming=True)] == ["O-1", "O-2"]
    assert await shop.neighbours(customer("C-1"), "referred") == []


async def test_kb_6_an_entity_that_is_deleted_takes_its_links_with_it(shop: KnowledgeBase) -> None:
    await shop.delete("Customer", "C-1")
    with pytest.raises(NotFound):
        await shop.get("Customer", "C-1")
    assert await shop.links(target=customer("C-1")) == [] and (await shop.get("Order", "O-1")).id == "O-1"
    with pytest.raises(NotFound):
        await shop.delete("Customer", "C-1")


async def test_kb_7_a_batch_is_made_whole_or_not_at_all_and_each_change_sees_the_ones_before_it(empty: KnowledgeBase) -> None:
    await empty.apply([
        Put(type="Customer", properties={"customer_id": "C-1", "name": "Hans"}),
        Put(type="Order", properties={"order_id": "O-1", "price": "5.00"}),
        Join(source=order("O-1"), type="placed_by", target=customer("C-1")),
        Patch(type="Order", id="O-1", properties={"note": "Laces"}),
    ])  # fmt: skip
    assert (await empty.get("Order", "O-1")).properties["note"] == "Laces" and len(await empty.links()) == 1
    # The last change does not fit, so the first is not made either.
    with pytest.raises(Unfit):
        await empty.apply([Put(type="Order", properties={"order_id": "O-2", "price": "1.00"}), Put(type="Order", properties={"order_id": "O-3"})])
    with pytest.raises(NotFound):
        await empty.apply([Delete(type="Order", id="O-1"), Join(source=order("O-1"), type="placed_by", target=customer("C-1"))])
    assert [one.id for one in await empty.find("Order")] == ["O-1"]
    await empty.apply([Part(source=order("O-1"), type="placed_by", target=customer("C-1")), Delete(type="Customer", id="C-1")])
    assert await empty.links() == [] and await empty.find("Customer") == []


async def test_kb_8_the_identity_of_an_entity_is_the_value_of_its_identity_property_as_text() -> None:
    ontology = Ontology.model_validate({"entity_types": [{"label": "Seat", "properties": [{"name": "number", "type": "integer", "identity": True}, {"name": "free", "type": "boolean"}]}]})
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from tinderbox.knowledge import SqliteStore

    with TemporaryDirectory() as folder, SqliteStore.create(Path(folder) / "k.sqlite") as store:
        seats = KnowledgeBase(ontology, store)
        made = await seats.put("Seat", {"number": 12, "free": True})
        assert (made.id, made.properties) == ("12", {"number": 12, "free": True}) and (await seats.get("Seat", "12")) == made


async def test_kb_9_what_a_knowledge_base_has_is_there_when_its_store_is_opened_again(tmp_path: Any, ontology: Ontology) -> None:
    from tinderbox.knowledge import SqliteStore

    with SqliteStore.create(tmp_path / "k.sqlite") as store:
        first = KnowledgeBase(ontology, store)
        await first.put("Customer", {"customer_id": "C-1", "name": "Hans Müller"})
        await first.put("Order", {"order_id": "O-1", "price": "5.00"})
        await first.link(order("O-1"), "placed_by", customer("C-1"))
    with SqliteStore.open(tmp_path / "k.sqlite") as store:
        again = KnowledgeBase(ontology, store)
        assert (await again.get("Order", "O-1")).properties == {"order_id": "O-1", "price": "5.00"}
        assert len(await again.links()) == 1 and [found.entity.id for found in await again.search("muller")] == ["C-1"]


# -- lists, in PostgREST's syntax ------------------------------------------------------


async def ids(shop: KnowledgeBase, type: str = "Order", **query: str) -> list[str]:
    return [one.id for one in await shop.find(type, parse_query_params(query))]


async def test_find_1_with_no_query_the_entities_of_a_type_come_by_their_id(shop: KnowledgeBase) -> None:
    assert [one.id for one in await shop.find("Order")] == ["O-1", "O-2", "O-3", "O-4"]
    assert await ids(shop, "Customer") == ["C-1", "C-2", "C-3"]


async def test_find_2_a_value_is_compared_as_its_type_says(shop: KnowledgeBase) -> None:
    # A decimal as a number, not as text: 1000.00 is more than 200.00, and 89.9 is 89.90.
    assert await ids(shop, price="gt.100") == ["O-2", "O-3"] and await ids(shop, price="eq.89.9") == ["O-1"]
    assert await ids(shop, price="lte.89.90") == ["O-1", "O-4"] and await ids(shop, items="gte.2") == ["O-2", "O-3"]
    assert await ids(shop, weight="lt.1") == ["O-1"]
    assert await ids(shop, placed_on="gte.2026-10-01") == ["O-1", "O-2", "O-4"] and await ids(shop, placed_on="eq.2026-10-05") == ["O-2", "O-4"]
    # A datetime as an instant, whatever offset it is written with.
    assert await ids(shop, "Customer", since="lt.2024-03-01T08:30:00Z") == ["C-1"] and await ids(shop, "Customer", since="gt.2024-03-01T10:00:00+02:00") == []
    assert await ids(shop, "Customer", tier="eq.gold") == ["C-1"]
    assert await ids(shop, paid="is.true") == ["O-1", "O-3"] and await ids(shop, paid="is.false") == ["O-2"] and await ids(shop, paid="eq.true") == ["O-1", "O-3"]


async def test_find_3_in_like_and_null(shop: KnowledgeBase) -> None:
    assert await ids(shop, price="in.(9.5,200)") == ["O-3", "O-4"] and await ids(shop, order_id="in.(O-2,O-9)") == ["O-2"]
    assert await ids(shop, note="like.*shoes*") == ["O-1"] and await ids(shop, note="like.*SHOES*") == [] and await ids(shop, note="ilike.*SHOES*") == ["O-1"]
    assert await ids(shop, note="like.Laces") == ["O-4"]
    assert await ids(shop, note="is.null") == ["O-3"] and await ids(shop, note="not.is.null") == ["O-1", "O-2", "O-4"]
    assert await ids(shop, weight="is.null") == ["O-2", "O-4"]


async def test_find_4_a_negated_condition_holds_for_an_entity_that_has_the_property_with_another_value(shop: KnowledgeBase) -> None:
    assert await ids(shop, paid="not.is.true") == ["O-2"] and await ids(shop, paid="neq.true") == ["O-2"]
    assert await ids(shop, price="not.gt.100") == ["O-1", "O-4"] and await ids(shop, note="not.like.*shoes*") == ["O-2", "O-4"]


async def test_find_5_conditions_are_joined_by_and_and_by_or_and_groups_nest(shop: KnowledgeBase) -> None:
    assert await ids(shop, price="gt.100", paid="is.true") == ["O-3"]
    assert await ids(shop, **{"or": "(paid.is.false,placed_on.lt.2026-10-01)"}) == ["O-2", "O-3"]
    assert await ids(shop, **{"or": "(price.lt.10,and(paid.is.true,items.gte.2))"}) == ["O-3", "O-4"]
    assert await ids(shop, **{"not.or": "(price.lt.10,paid.is.true)"}) == ["O-2"]
    assert await ids(shop, **{"and": "(price.gt.50,price.lt.500)"}) == ["O-1", "O-3"]


async def test_find_6_order_limit_offset_and_select(shop: KnowledgeBase) -> None:
    assert await ids(shop, order="price.desc") == ["O-2", "O-3", "O-1", "O-4"] and await ids(shop, order="placed_on.desc,price") == ["O-4", "O-2", "O-1", "O-3"]
    assert await ids(shop, order="weight.asc.nullsfirst") == ["O-2", "O-4", "O-1", "O-3"] and await ids(shop, order="weight.desc.nullslast") == ["O-3", "O-1", "O-2", "O-4"]
    assert await ids(shop, order="price", limit="2") == ["O-4", "O-1"] and await ids(shop, order="price", limit="2", offset="2") == ["O-3", "O-2"]
    found = await shop.find("Order", parse_query_params({"select": "price,note", "order_id": "in.(O-1,O-3)"}))
    assert [one.properties for one in found] == [{"price": "89.90", "note": "Trail Runner shoes, size 44"}, {"price": "200.00"}]
    assert (await shop.find("Order", parse_query_params({"select": "*", "limit": "1"})))[0].properties["order_id"] == "O-1"


async def test_find_7_a_query_that_the_ontology_does_not_bear_is_refused(shop: KnowledgeBase) -> None:
    for query, said in (
        ({"colour": "eq.red"}, "'colour' is not a property of 'Order'"),
        ({"price": "gt.cheap"}, "'Order.price' is a decimal, and 'cheap' is not"),
        ({"items": "eq.1.5"}, "'Order.items' is a integer"),
        ({"placed_on": "eq.yesterday"}, "'Order.placed_on' is a date"),
        ({"price": "like.8*"}, "a pattern is asked of text"),
        ({"note": "is.true"}, "'is.true' is asked of a Boolean"),
        ({"extra": "eq.1"}, "is a json, which is not compared"),
        ({"order": "extra"}, "is a json, which is not compared"),
        ({"note": "fts.shoes"}, "a search of text is asked of the search"),
        ({"select": "count()"}, "an aggregate is not answered here"),
        ({"select": "cost:price"}, "no alias"),
        ({"select": "colour"}, "'colour' is not a property"),
        ({"limit": "500"}, "limit must be between 1 and 100"),
        ({"offset": "-1"}, "offset must not be negative"),
    ):
        with pytest.raises(QueryValidationError, match=said):
            await shop.find("Order", parse_query_params(query))
    with pytest.raises(QueryValidationError, match="'Shop' is not an entity type"):
        await shop.find("Shop")


def test_find_8_a_query_that_is_not_in_the_syntax_is_a_parse_error() -> None:
    for query in ({"price": "100"}, {"price": "above.100"}, {"limit": "ten"}, {"Price": "eq.1"}, {"price": "in.9,10"}, {"note": "is.maybe"}, {"order": "price.up"}):
        with pytest.raises((QueryParseError, QueryValidationError)):
            from tinderbox.knowledge import Ontology as _Ontology, compiled

            compiled(_Ontology.model_validate(SHOP), "Order", parse_query_params(query))


# -- the search ------------------------------------------------------------------------


async def found(shop: KnowledgeBase, text: str, **how: Any) -> list[tuple[str, float]]:
    return [(one.entity.id, round(one.score, 2)) for one in await shop.search(text, **how)]


async def test_search_1_a_part_of_a_text_finds_its_entity_with_the_score_1(shop: KnowledgeBase) -> None:
    assert await found(shop, "Runner") == [("O-1", 1.0)] and await found(shop, "club") == [("O-2", 1.0)]
    assert await found(shop, "ller") == [("C-1", 1.0), ("C-2", 1.0)]


async def test_search_2_capitals_and_marks_on_letters_make_no_difference(shop: KnowledgeBase) -> None:
    assert await found(shop, "RUNNER") == [("O-1", 1.0)] and (await found(shop, "muller"))[0] == ("C-1", 1.0) and (await found(shop, "MÜLLER"))[0] == ("C-1", 1.0)
    assert fold("Müller ÉCOLE Straße") == "muller ecole strasse"


async def test_search_3_a_text_with_a_mistake_finds_what_shares_enough_of_its_trigrams_the_best_first(shop: KnowledgeBase) -> None:
    assert await found(shop, "mueler") == [("C-2", 0.75)]
    assert await found(shop, "trail runer shoes") == [("O-1", 0.93)]
    # "meuller" has five trigrams.  "muller" has three of them, "mueller" two and "meunier" one; the order is by that share.
    assert await found(shop, "meuller", least=0.1) == [("C-1", 0.6), ("C-2", 0.4), ("C-3", 0.2)]
    assert await found(shop, "meuller", least=0.3) == [("C-1", 0.6), ("C-2", 0.4)]
    assert await found(shop, "meuller") == [("C-1", 0.6)] and await found(shop, "meuller", least=0.1, limit=1) == [("C-1", 0.6)]


async def test_search_4_a_search_can_be_of_one_type_and_reads_text_properties_only(shop: KnowledgeBase) -> None:
    assert await found(shop, "ller", type="Order") == [] and await found(shop, "ller", type="Customer") == [("C-1", 1.0), ("C-2", 1.0)]
    # An identity, a decimal, a date and an enumeration are found by a list, not by the search: "gold" is a tier.
    assert await found(shop, "gold") == [] and await found(shop, "89.90") == [] and [one for one, _ in await found(shop, "O-1")] == ["O-1"]
    with pytest.raises(Unfit):
        await shop.search("ller", type="Shop")


async def test_search_5_a_search_of_fewer_than_three_characters_is_an_error(shop: KnowledgeBase) -> None:
    for text in ("", "ab", "é"):
        with pytest.raises(ValueError, match="three characters or more"):
            await shop.search(text)


async def test_search_6_the_search_follows_each_write(shop: KnowledgeBase) -> None:
    await shop.patch("Order", "O-1", {"note": "Hiking boots"})
    assert await found(shop, "Runner") == [] and await found(shop, "hiking") == [("O-1", 1.0)]
    await shop.delete("Order", "O-1")
    assert await found(shop, "hiking") == []
    # A subclass folds as its language does, when it is indexed and when it is asked for.

    class German(KnowledgeBase):
        def fold(self, text: str) -> str:
            return super().fold(text.replace("ü", "ue").replace("Ü", "Ue"))

    german = German(shop.ontology, shop.store)
    await german.put("Customer", {"customer_id": "C-1", "name": "Hans Müller"})
    assert (await found(german, "mueller"))[0][1] == 1.0 and {one for one, _ in await found(german, "Müller")} == {"C-1", "C-2"}
