"""What the tests of the bridge share: the returns desk, a shop's ontology
with returns in it, and which facts each message of the desk makes."""

from __future__ import annotations

import asyncio
import importlib.util
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

from charter.model.protocol import Protocol

from tinderbox.bridge import Bridge, BridgePlugin, Facts, GatedBridge
from tinderbox.host import Dispatcher, Host
from tinderbox.knowledge import Knowledge
from tinderbox.log import Log, SqliteLog
from tinderbox.service import KnowledgeService

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT = ROOT / "examples" / "returns-desk" / "refund.protocol.json"
ROLES = ("customer", "support", "carrier", "payments", "finance")


def example(folder: str, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"bridge_example_{name}", ROOT / "examples" / folder / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DESK = example("returns-desk", "desk")

# The actors of the desk, where a deployment of a test names them: ``bridge_data:carrier``.
customer = DESK.customer
support = DESK.support
carrier = DESK.carrier
payments = DESK.payments
finance = DESK.finance

SHOP: dict[str, Any] = {
    "entity_types": [
        {"label": "Order", "properties": [{"name": "order_id", "identity": True}, {"name": "item"}]},
        {
            "label": "Return",
            "description": "A return of an item of an order.",
            "properties": [
                {"name": "return_id", "identity": True},
                {"name": "item", "required": True},
                {"name": "reason"},
                {"name": "decision"},
                {"name": "label"},
                {"name": "received", "type": "datetime"},
                {"name": "amount", "type": "decimal"},
                {"name": "settlement"},
            ],
        },
    ],
    "relationships": [{"type": "of_order", "source": "Return", "target": "Order"}],
}

FACTS: dict[str, Any] = {
    "Refund": {
        "RequestReturn": [
            {"entity": "Return", "id": "returnId", "set": {"item": "item", "reason": "reason"}},
            {"link": "of_order", "from": {"Return": "returnId"}, "to": {"Order": "orderId"}},
        ],
        "Approve": [{"entity": "Return", "id": "returnId", "set": {"decision": "decision", "label": "label"}}],
        "Reject": [{"entity": "Return", "id": "returnId", "set": {"decision": "decision", "settlement": "settlement"}}],
        "Received": [{"entity": "Return", "id": "returnId", "set": {"received": "receivedAt"}}],
        "Refund": [{"entity": "Return", "id": "returnId", "set": {"amount": "amount"}}],
        "Refunded": [{"entity": "Return", "id": "returnId", "set": {"settlement": "settlement"}}],
    }
}

QUICK = 0.05
"""The ``idle`` of a bridge in a test: how long it takes to see that it
was asked to stop."""


async def desk_run(log: SqliteLog, refund: Protocol, returns: int) -> None:
    """Run *returns* returns of the desk to their end, with a function at
    each role: the log then has each message of each."""
    host = Host(log, [(refund, role) for role in ROLES])
    DESK.begin(host, refund, returns)
    async for _ in Dispatcher(host, log, DESK.actors(refund)).run():
        pass


async def until(condition: Callable[[], bool], *, within: float = 5.0) -> None:
    async with asyncio.timeout(within):
        while not condition():
            await asyncio.sleep(0.01)


@asynccontextmanager
async def running(bridge: Bridge) -> AsyncIterator[asyncio.Task[None]]:
    """*bridge*, running as a task until the block is left."""
    task = asyncio.create_task(bridge.run())
    try:
        yield task
    finally:
        bridge.stop()
        async with asyncio.timeout(5):
            await asyncio.wait({task})


async def applied(bridge: Bridge, log: Log) -> None:
    """Run *bridge* until it has come to the end of *log*, and stop it.
    An error of the run is raised."""
    async with running(bridge) as task:
        await until(lambda: task.done() or bridge.offset == log.end())
    task.result()


async def whole(knowledge: Knowledge) -> dict[str, Any]:
    """Each return and each of its links, as two knowledge bases are
    compared by."""
    returns = {one.id: one.properties for one in await knowledge.find("Return")}
    links = sorted((link.source.id, link.type, link.target.id) for link in await knowledge.links())
    return {"returns": returns, "links": links}


class QuickBridge(BridgePlugin):
    """The bridge plugin, with the ``idle`` of the tests."""

    def bridge(self, log: Log, service: KnowledgeService, protocols: list[Protocol]) -> Bridge:
        return GatedBridge(log, service, self.config.role, protocols, Facts.from_mapping(self.config.facts), name=self.config.mark, idle=QUICK)
