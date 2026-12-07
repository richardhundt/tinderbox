"""What the tests of the bridge share: the protocol of the returns desk, a
log, and a knowledge base with the orders of the shop."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from bridge_data import DESK, SHOP
from charter.model.protocol import Protocol

from tinderbox.knowledge import KnowledgeBase, Ontology, SqliteStore
from tinderbox.log import SqliteLog


@pytest.fixture(scope="session")
def refund() -> Protocol:
    return DESK.protocol()


@pytest.fixture
def log(tmp_path: Path) -> Iterator[SqliteLog]:
    with SqliteLog.create(tmp_path / "desk.sqlite") as made:
        yield made


@pytest.fixture
async def knowledge(tmp_path: Path) -> AsyncIterator[KnowledgeBase]:
    """A knowledge base with the orders of the first three returns, and no
    return yet."""
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as store:
        made = KnowledgeBase.create(store, Ontology.model_validate(SHOP))
        for number in (1, 2, 3):
            await made.put("Order", {"order_id": f"O-{number}", "item": "Trail Runner shoes, size 44"})
        yield made
