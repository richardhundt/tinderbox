"""What the tests of the tools share: a knowledge service with a shop in
it and the protocol of the returns desk loaded, and a turn of support."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import charter.protocol
import pytest
from charter.model.protocol import Protocol
from tools_data import SHOP, support_turn

from tinderbox.actors import ModelActor, TurnContext
from tinderbox.knowledge import Ontology, Ref
from tinderbox.service import KnowledgeService

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def document() -> Any:
    return json.loads((ROOT / "examples" / "returns-desk" / "refund.protocol.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def refund(document: Any) -> Protocol:
    return charter.protocol.load(document)


@pytest.fixture
async def service(tmp_path: Path, document: Any) -> AsyncIterator[KnowledgeService]:
    """Two customers, three orders and a ticket; the protocol is loaded,
    and support may read orders and customers."""
    with KnowledgeService.create(tmp_path / "kb", Ontology.model_validate(SHOP)) as made:
        knowledge, admin = made.knowledge, made.administration
        await knowledge.put("Customer", {"customer_id": "C-1", "name": "Hans Müller", "tier": "gold"})
        await knowledge.put("Customer", {"customer_id": "C-2", "name": "Anna Mueller"})
        await knowledge.put("Order", {"order_id": "O-1", "item": "Trail Runner shoes, size 44", "price": "89.90", "status": "delivered"})
        await knowledge.put("Order", {"order_id": "O-2", "item": "Laces", "price": "9.50", "status": "delivered"})
        await knowledge.put("Order", {"order_id": "O-3", "item": "Hiking boots", "price": "249.00", "status": "returned"})
        await knowledge.put("Ticket", {"ticket_id": "T-1", "text": "Müller asks where the laces are"})
        for order, customer in (("O-1", "C-1"), ("O-2", "C-1"), ("O-3", "C-2")):
            await knowledge.link(Ref(type="Order", id=order), "placed_by", Ref(type="Customer", id=customer))
        await knowledge.link(Ref(type="Ticket", id="T-1"), "about", Ref(type="Order", id="O-2"))
        await admin.load(document)
        await admin.grant("Refund/support", "Order:read")
        await admin.grant("Refund/support", "Customer:read")
        yield made


@pytest.fixture
def turn(refund: Protocol) -> Any:
    return support_turn(refund)


@pytest.fixture
def context(refund: Protocol, turn: Any) -> TurnContext:
    """What a tool is handed in a turn of support."""
    return ModelActor(refund).context(turn)
