"""What the tests of the knowledge base share: an ontology of a shop, and
a knowledge base with a few customers and orders."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from shop_data import CUSTOMERS, ORDERS, PLACED, SHOP, customer, order

from tinderbox.knowledge import KnowledgeBase, Ontology, SqliteStore

@pytest.fixture(scope="session")
def ontology() -> Ontology:
    return Ontology.model_validate(SHOP)


@pytest.fixture
def empty(tmp_path: Path, ontology: Ontology) -> Iterator[KnowledgeBase]:
    """A knowledge base with nothing in it."""
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        yield KnowledgeBase.create(store, ontology)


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
