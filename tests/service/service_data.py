"""The ontology of the shop that the tests of the knowledge service share."""

from __future__ import annotations

from typing import Any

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
