"""What the tests of the gate share: a protocol in two versions, a gate,
and a knowledge base of a shop to stand in front of."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from flint.ail import Charters
from flint.document import ProtocolDocument
from flint.model.protocol import Protocol

from tinderbox.gate import Gate, SqliteGrantStore
from tinderbox.knowledge import KnowledgeBase, Ontology, Ref, SqliteStore

REFUND = """
protocol Refund {
  roles { customer: Agent; support: Agent; }
  bindings {
    returnId: String @key @external;
    reason: String @external;
    answer: String;
  }
  messages {
    customer -> support.Ask { in returnId; in reason; }
    support -> customer.Answer { in returnId; in reason; out answer; }
  }
}
"""

# The same protocol by its name, with one role more: another version of it.
LATER = REFUND.replace("support: Agent; }", "support: Agent; warehouse: Agent; }").replace(
    "out answer; }\n  }", "out answer; }\n    support -> warehouse.Fetch { in returnId; in answer; }\n  }"
)

SHOP: dict[str, Any] = {
    "entity_types": [
        {"label": "Customer", "properties": [{"name": "customer_id", "identity": True}, {"name": "name", "required": True}]},
        {"label": "Order", "properties": [{"name": "order_id", "identity": True}, {"name": "price", "type": "decimal", "required": True}, {"name": "note"}]},
        {"label": "Ticket", "properties": [{"name": "ticket_id", "identity": True}, {"name": "text"}]},
    ],
    "relationships": [
        {"type": "placed_by", "source": "Order", "target": "Customer"},
        {"type": "about", "source": "Ticket", "target": "Order"},
    ],
}

NOUNS = ["Customer", "Order", "Ticket"]


def compiled(charter: str) -> Protocol:
    return ProtocolDocument.from_json(Charters().documents(charter)["Refund"]).protocol


@pytest.fixture(scope="session")
def refund() -> Protocol:
    """A protocol with the roles ``customer`` and ``support``."""
    return compiled(REFUND)


@pytest.fixture(scope="session")
def later() -> Protocol:
    """A later version of it, of the same name, with the role ``warehouse``
    as well."""
    return compiled(LATER)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteGrantStore]:
    with SqliteGrantStore.create(tmp_path / "grants.sqlite") as made:
        yield made


@pytest.fixture
def gate(store: SqliteGrantStore, refund: Protocol) -> Gate:
    """A gate for the shop's types, with the protocol loaded and no grant."""
    return Gate(store, nouns=NOUNS, protocols=[refund])


def ref(type: str, id: str) -> Ref:
    return Ref(type=type, id=id)


@pytest.fixture
async def shop(tmp_path: Path) -> Any:
    """A knowledge base with two customers, two orders that they placed,
    and a ticket about one order."""
    with SqliteStore.create(tmp_path / "knowledge.sqlite") as made:
        knowledge = KnowledgeBase(Ontology.model_validate(SHOP), made)
        await knowledge.put("Customer", {"customer_id": "C-1", "name": "Hans Müller"})
        await knowledge.put("Customer", {"customer_id": "C-2", "name": "Anna Mueller"})
        await knowledge.put("Order", {"order_id": "O-1", "price": "89.90", "note": "Trail Runner shoes"})
        await knowledge.put("Order", {"order_id": "O-2", "price": "9.50", "note": "Laces for Hans Müller"})
        await knowledge.put("Ticket", {"ticket_id": "T-1", "text": "Müller asks where the laces are"})
        await knowledge.link(ref("Order", "O-1"), "placed_by", ref("Customer", "C-1"))
        await knowledge.link(ref("Order", "O-2"), "placed_by", ref("Customer", "C-2"))
        await knowledge.link(ref("Ticket", "T-1"), "about", ref("Order", "O-2"))
        yield knowledge
