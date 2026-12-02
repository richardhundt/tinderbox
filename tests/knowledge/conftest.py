"""What the tests of the knowledge base share: an ontology of a shop, and
a knowledge base with a few customers and orders."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tinderbox.knowledge import KnowledgeBase, Ontology, Ref, SqliteStore

SHOP: dict[str, Any] = {
    "entity_types": [
        {
            "label": "Customer",
            "properties": [
                {"name": "customer_id", "identity": True},
                {"name": "name", "required": True},
                {"name": "tier", "type": "Tier"},
                {"name": "since", "type": "datetime"},
            ],
        },
        {
            "label": "Order",
            "description": "An order of the shop.",
            "properties": [
                {"name": "order_id", "identity": True, "description": "The shop's order number, such as O-1"},
                {"name": "price", "type": "decimal", "required": True},
                {"name": "items", "type": "integer"},
                {"name": "weight", "type": "float"},
                {"name": "placed_on", "type": "date"},
                {"name": "paid", "type": "boolean"},
                {"name": "note"},
                {"name": "extra", "type": "json"},
            ],
        },
    ],
    "relationships": [
        {"type": "placed_by", "source": "Order", "target": "Customer"},
        {"type": "referred", "source": "Customer", "target": "Customer"},
    ],
    "enumerations": {"Tier": [{"value": "gold", "description": "Spends a lot."}, {"value": "plain"}]},
}

ORDERS = [
    {"order_id": "O-1", "price": "89.90", "items": 1, "weight": 0.8, "placed_on": "2026-10-01", "paid": True, "note": "Trail Runner shoes, size 44"},
    {"order_id": "O-2", "price": "1000.00", "items": 12, "placed_on": "2026-10-05", "paid": False, "note": "Twelve pairs for the club"},
    {"order_id": "O-3", "price": "200.00", "items": 2, "weight": 1.6, "placed_on": "2026-09-30", "paid": True},
    {"order_id": "O-4", "price": "9.50", "items": 1, "placed_on": "2026-10-05", "note": "Laces"},
]
CUSTOMERS = [
    {"customer_id": "C-1", "name": "Hans Müller", "tier": "gold", "since": "2024-03-01T09:00:00+01:00"},
    {"customer_id": "C-2", "name": "Anna Mueller", "tier": "plain"},
    {"customer_id": "C-3", "name": "Jean Meunier"},
]
PLACED = {"O-1": "C-1", "O-2": "C-1", "O-3": "C-2", "O-4": "C-3"}


def order(name: str) -> Ref:
    return Ref(type="Order", id=name)


def customer(name: str) -> Ref:
    return Ref(type="Customer", id=name)


@pytest.fixture(scope="session")
def ontology() -> Ontology:
    return Ontology.model_validate(SHOP)


@pytest.fixture
def empty(tmp_path: Path, ontology: Ontology) -> Iterator[KnowledgeBase]:
    """A knowledge base with nothing in it."""
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        yield KnowledgeBase(ontology, store)


@pytest.fixture
async def shop(empty: KnowledgeBase) -> KnowledgeBase:
    """A knowledge base with three customers, four orders and who placed
    each."""
    for one in CUSTOMERS:
        await empty.put("Customer", one)
    for one in ORDERS:
        await empty.put("Order", one)
    for name, by in PLACED.items():
        await empty.link(order(name), "placed_by", customer(by))
    return empty
