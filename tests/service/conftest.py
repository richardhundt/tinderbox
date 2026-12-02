"""What the tests of the knowledge service share: a deployment in a
directory with a shop in it, and the protocol of the returns desk."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from service_data import SHOP

from tinderbox.knowledge import KnowledgeBase, Ontology, Ref
from tinderbox.service import KnowledgeService

ROOT = Path(__file__).resolve().parents[2]

def ref(type: str, id: str) -> Ref:
    return Ref(type=type, id=id)


@pytest.fixture(scope="session")
def document() -> Any:
    """The document of the returns desk's protocol, with the verdict that
    shows it safe: ``Refund``, with five roles."""
    return json.loads((ROOT / "examples" / "returns-desk" / "refund.protocol.json").read_text(encoding="utf-8"))


@pytest.fixture
async def service(tmp_path: Path, document: Any) -> AsyncIterator[KnowledgeService]:
    """A deployment with two customers, two orders that they placed and a
    ticket about one order; the protocol is loaded, and nothing is
    granted."""
    with KnowledgeService.create(tmp_path / "deployment", Ontology.model_validate(SHOP)) as made:
        knowledge = made.knowledge
        await knowledge.put("Customer", {"customer_id": "C-1", "name": "Hans Müller"})
        await knowledge.put("Customer", {"customer_id": "C-2", "name": "Anna Mueller"})
        await knowledge.put("Order", {"order_id": "O-1", "price": "89.90", "note": "Trail Runner shoes"})
        await knowledge.put("Order", {"order_id": "O-2", "price": "9.50", "note": "Laces for Hans Müller"})
        await knowledge.put("Ticket", {"ticket_id": "T-1", "text": "Müller asks where the laces are"})
        await knowledge.link(ref("Order", "O-1"), "placed_by", ref("Customer", "C-1"))
        await knowledge.link(ref("Order", "O-2"), "placed_by", ref("Customer", "C-2"))
        await knowledge.link(ref("Ticket", "T-1"), "about", ref("Order", "O-2"))
        await made.administration.load(document)
        yield made


@pytest.fixture
def shop(service: KnowledgeService) -> KnowledgeBase:
    """The knowledge base of the deployment, with nothing in front."""
    return service.knowledge
