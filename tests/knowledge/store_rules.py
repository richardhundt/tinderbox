"""The rules of every store, as tests (``docs/knowledge.md``, STORE-1 to
STORE-5 and STORE-9).  A test module of one store calls each with a function that
makes an empty store."""

from __future__ import annotations

from collections.abc import Callable

from tinderbox.knowledge import AddLink, Cell, Condition, DropEntity, DropLink, Link, Order, Ref, Selection, SetEntity, Store

Make = Callable[[], Store]


def entity(of: str, key: str, /, **cells: Cell) -> SetEntity:
    return SetEntity(Ref(type=of, id=key), cells, {name: str(cell.text).lower() for name, cell in cells.items() if cell.text is not None})


def text(value: str) -> Cell:
    return Cell(value=value, text=value)


def number(value: float) -> Cell:
    return Cell(value=value, number=value)


def seeded(make: Make) -> Store:
    store = make()
    store.apply([
        entity("Order", "O-1", note=text("Trail shoes"), price=number(89.9)),
        entity("Order", "O-2", note=text("Laces"), price=number(1000.0)),
        entity("Order", "O-3", price=number(200.0)),
        entity("Customer", "C-1", name=text("Hans")),
        AddLink(Link(source=Ref(type="Order", id="O-1"), type="placed_by", target=Ref(type="Customer", id="C-1"))),
        AddLink(Link(source=Ref(type="Order", id="O-2"), type="placed_by", target=Ref(type="Customer", id="C-1"))),
    ])  # fmt: skip
    return store


def store_1_an_entity_is_its_cells_and_a_set_replaces_them(make: Make) -> None:
    store = seeded(make)
    assert store.entity(Ref(type="Order", id="O-1")) == {"note": "Trail shoes", "price": 89.9}
    assert store.entity(Ref(type="Order", id="O-9")) is None and store.entity(Ref(type="Customer", id="O-1")) is None
    store.apply([entity("Order", "O-1", price=number(5.0))])
    assert store.entity(Ref(type="Order", id="O-1")) == {"price": 5.0}
    # An entity with no cell is there all the same.
    store.apply([SetEntity(Ref(type="Order", id="O-7"), {}, {})])
    assert store.entity(Ref(type="Order", id="O-7")) == {}


def store_2_a_batch_is_made_whole_or_not_at_all(make: Make) -> None:
    store = seeded(make)

    class Broken:
        """Not a write: the store cannot make it."""

    try:
        store.apply([entity("Order", "O-8", price=number(1.0)), DropEntity(Ref(type="Order", id="O-1")), Broken()])  # type: ignore[list-item]
    except Exception:
        pass
    # A store that takes no notice of what it does not know made the two writes; one that refuses made none.  Neither made one.
    made = store.entity(Ref(type="Order", id="O-8")) is not None
    dropped = store.entity(Ref(type="Order", id="O-1")) is None
    assert made == dropped


def store_3_a_selection_compares_text_as_text_and_numbers_as_numbers(make: Make) -> None:
    store = seeded(make)

    def ids(*where: Condition, **more: object) -> list[str]:
        return [ref.id for ref, _ in store.entities(Selection(type="Order", where=list(where), **more))]  # type: ignore[arg-type]

    assert ids() == ["O-1", "O-2", "O-3"]
    assert ids(Condition("price", "number", ">", 100.0)) == ["O-2", "O-3"]
    assert ids(Condition("price", "number", "in", [89.9, 200.0])) == ["O-1", "O-3"]
    assert ids(Condition("note", "text", "=", "Laces")) == ["O-2"]
    assert ids(Condition("note", "text", "like", "*shoes")) == ["O-1"] and ids(Condition("note", "text", "like", "*SHOES")) == []
    assert ids(Condition("note", "text", "ilike", "*SHOES")) == ["O-1"]
    # ``null`` holds for an entity without the property; a negated condition only for one that has it.
    assert ids(Condition("note", "text", "null", None)) == ["O-3"] and ids(Condition("note", "text", "null", None, negated=True)) == ["O-1", "O-2"]
    assert ids(Condition("note", "text", "=", "Laces", negated=True)) == ["O-1"]
    assert ids(order=[Order("price", "number", descending=True)]) == ["O-2", "O-3", "O-1"]
    assert ids(order=[Order("note", "text", nulls="first")]) == ["O-3", "O-2", "O-1"]
    assert ids(order=[Order("price", "number")], limit=1, offset=1) == ["O-3"]


def store_4_links_are_read_from_either_end_and_go_with_their_entity(make: Make) -> None:
    store = seeded(make)
    hans, first = Ref(type="Customer", id="C-1"), Ref(type="Order", id="O-1")
    assert [link.source.id for link in store.links(None, "placed_by", hans)] == ["O-1", "O-2"]
    assert [link.target.id for link in store.links(first, None, None)] == ["C-1"]
    assert store.links(first, "returned_by", None) == [] and len(store.links(None, None, None)) == 2
    # The same link again is one link; a link that is dropped is gone.
    store.apply([AddLink(Link(source=first, type="placed_by", target=hans)), DropLink(Link(source=Ref(type="Order", id="O-2"), type="placed_by", target=hans))])
    assert [link.source.id for link in store.links(None, None, hans)] == ["O-1"]
    # An entity that is dropped takes its links with it, from either end.
    store.apply([DropEntity(hans)])
    assert store.links(None, None, None) == [] and store.entity(first) is not None


def store_5_candidates_are_the_texts_that_have_a_trigram(make: Make) -> None:
    store = seeded(make)
    found = store.candidates(["sho", "xyz"], None, 10)
    assert [(one.ref.id, one.name, one.text) for one in found] == [("O-1", "note", "trail shoes")]
    assert {one.ref.id for one in store.candidates(["ace", "han"], None, 10)} == {"O-2", "C-1"}
    assert [one.ref.id for one in store.candidates(["ace", "han"], "Customer", 10)] == ["C-1"]
    assert store.candidates([], None, 10) == [] and store.candidates(['a"b', "ail"], None, 10)[0].ref.id == "O-1"
    assert len(store.candidates(["ace", "han", "sho"], None, 2)) == 2
    # The text of an entity that is set again, or dropped, is not found.
    store.apply([entity("Order", "O-1", price=number(1.0)), DropEntity(Ref(type="Customer", id="C-1"))])
    assert store.candidates(["sho", "han"], None, 10) == []


def store_9_the_ontology_is_kept_as_a_document_and_is_set_with_writes_or_not_at_all(make: Make) -> None:
    store = make()
    assert store.ontology() is None and store.refs() == []
    store.set_ontology({"entity_types": [], "any": ["thing", 1]})
    # A store does not read the document: it gives back what it was given.
    assert store.ontology() == {"entity_types": [], "any": ["thing", 1]}
    store.set_ontology({"version": 2}, [entity("Order", "O-1", price=number(1.0)), entity("Customer", "C-1", name=text("Hans"))])
    assert store.ontology() == {"version": 2} and store.entity(Ref(type="Order", id="O-1")) == {"price": 1.0}
    assert store.refs() == [Ref(type="Customer", id="C-1"), Ref(type="Order", id="O-1")]

    class Broken:
        """Not a write: the store cannot make it."""

    try:
        store.set_ontology({"version": 3}, [entity("Order", "O-2", price=number(2.0)), Broken()])  # type: ignore[list-item]
    except Exception:
        pass
    # The document and the writes are made together or not at all.
    assert (store.ontology() == {"version": 3}) == (store.entity(Ref(type="Order", id="O-2")) is not None)


def store_10_a_mark_is_a_document_under_a_name_and_is_kept_with_a_batch_or_not_at_all(make: Make) -> None:
    store = make()
    assert store.mark("host-log") is None
    # A store does not read the document: it gives back what it was given.
    document = {"offset": 3, "digest": "abc", "set_aside": [{"offset": 1, "error": "SchemaViolationError", "why": "Größe"}], "any": [1, None, True]}
    store.apply([entity("Order", "O-1", price=number(1.0))], ("host-log", document))
    assert store.mark("host-log") == document and store.entity(Ref(type="Order", id="O-1")) == {"price": 1.0}
    # A mark alone, with no write; and each name has its own.
    store.apply([], ("host-log", {"offset": 4}))
    store.apply([], ("another", "a text is a document too"))
    assert store.mark("host-log") == {"offset": 4} and store.mark("another") == "a text is a document too" and store.mark("nobody's") is None
    # A batch with no mark leaves the marks as they were.
    store.apply([entity("Order", "O-2", price=number(2.0))])
    assert store.mark("host-log") == {"offset": 4}

    class Broken:
        """Not a write: the store cannot make it."""

    try:
        store.apply([entity("Order", "O-3", price=number(3.0)), Broken()], ("host-log", {"offset": 9}))  # type: ignore[list-item]
    except Exception:
        pass
    # The writes and the mark are made together or not at all.
    assert store.mark("host-log") == {"offset": 4} and store.entity(Ref(type="Order", id="O-3")) is None
