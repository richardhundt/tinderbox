"""The bridge as a plugin (``docs/bridge.md``, BRIDGE-9 and BRIDGE-10): a
deployment of the returns desk with a knowledge server, under the kernel.
The bridge writes through the gate, as a role of its own.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from charter.engine import Engine
from bridge_data import DESK, DOCUMENT, FACTS, SHOP, until

from tinderbox.bridge import Bridge, GatedBridge, InvalidFactsError
from firebox import BadEntry, Entry, Kernel, NotActive, NotProvided, plugins, Unmet
from tinderbox.knowledge import Ontology
from tinderbox.log import Log
from tinderbox.runtime import Runtime
from tinderbox.service import KnowledgeService, PermissionDeniedError

SCOPES = ("Return:write", "Order:read", "knowledge.marks:read", "knowledge.marks:write")
"""What the facts of the returns desk take: to write a return, to read the
order that it is linked to, and to keep the mark."""


async def shop(directory: Path, role: str = "bridge", scopes: tuple[str, ...] = SCOPES) -> None:
    """A knowledge base of the shop, as its operator made it: the orders,
    and the scopes of the role that the bridge writes as."""
    with KnowledgeService.create(directory, Ontology.model_validate(SHOP)) as service:
        for number in (1, 2, 3):
            await service.knowledge.put("Order", {"order_id": f"O-{number}", "item": "Trail Runner shoes, size 44"})
        for scope in scopes:
            await service.administration.grant(role, scope)


def desk(**bridge: Any) -> list[Entry]:
    """The returns desk with a knowledge server and the bridge: a function
    at each role."""
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="runtime", config={"protocols": [str(DOCUMENT)]}),
        Entry(id="knowledge", name="knowledge-server", config={"directory": "kb"}),
        *(Entry(id=role, name="function", config={"role": f"Refund/{role}", "function": f"bridge_data:{role}"}) for role in ("customer", "support", "carrier", "payments", "finance")),
        Entry(id="bridge", name="bridge_data:QuickBridge", config={"facts": FACTS, **bridge}),
    ]


async def test_bridge_9_a_deployment_writes_the_facts_of_its_messages_through_the_gate(tmp_path: Path) -> None:
    await shop(tmp_path / "kb")
    kernel = Kernel(plugins(desk()), root=tmp_path)
    # The bridge needs the log, the runtime and the knowledge service, and is mounted after them.
    assert kernel.order()[-1] == "bridge" and [one.__name__ for one in kernel.plugins["bridge"].needs] == ["Log", "Runtime", "KnowledgeService"]
    async with kernel:
        runtime, log, service, bridge = kernel.get(Runtime), kernel.get(Log), kernel.get(KnowledgeService), kernel.get(Bridge)
        # It writes as the role of its entry, ``bridge`` when none is named, through the gate of the knowledge service.
        assert isinstance(bridge, GatedBridge) and bridge.role == "bridge" and bridge.service is service and bridge.name == "host-log"
        # It is attached to the runtime as a consumer of the log, by the id of its entry.
        assert runtime.consumers() == {"bridge": bridge}
        protocol, _ = runtime.role("Refund/support")
        DESK.begin(runtime.host, protocol, 2)
        engine = Engine(protocol)
        await until(lambda: len(DESK.whole(protocol, log)) == 2 and all(engine.done(record) for record in DESK.whole(protocol, log).values()))
        await until(lambda: bridge.offset == log.end())
        first = (await service.knowledge.get("Return", "R-1")).properties
        assert (first["decision"], first["settlement"], first["amount"]) == ("approved", "refunded", "89.90")
        assert [link.target.id for link in await service.knowledge.links(type="of_order")] == ["O-1", "O-2"]
        assert (await bridge.position()).set_aside == ()

        # A grant that is taken is gone from the next write: the entry is set aside, in the service's words.
        await service.administration.revoke("bridge", "Return:write")
        DESK.begin(runtime.host, protocol, 3)
        await until(lambda: len(DESK.whole(protocol, log)) == 3 and all(engine.done(record) for record in DESK.whole(protocol, log).values()))
        await until(lambda: bridge.offset == log.end())
        aside = (await bridge.position()).set_aside
        assert len(aside) > 0 and all(one.error == "PermissionDeniedError" and "Return:write" in one.why for one in aside)
        # Granted again, and tried again: the facts are there.
        await service.administration.grant("bridge", "Return:write")
        assert await bridge.retry() == [one.offset for one in aside]
        assert (await service.knowledge.get("Return", "R-3")).properties["settlement"] == "refunded"
    # Unmounted: the bridge is not provided any more, it is no consumer of the runtime, and its run has ended.
    with pytest.raises(NotProvided):
        kernel.get(Bridge)
    assert runtime.consumers() == {}

    # A deployment that stops leaves the facts of each message that was sent: the bridge is asked to stop, and first
    # comes to the end of the log.  Here three returns are begun, and the deployment stops before the bridge has read them.
    (tmp_path / "stops").mkdir()
    await shop(tmp_path / "stops" / "kb")
    idle = [entry for entry in desk() if entry.name != "function"]
    async with Kernel(plugins(idle), root=tmp_path / "stops") as kernel:
        runtime, log, service, bridge = kernel.get(Runtime), kernel.get(Log), kernel.get(KnowledgeService), kernel.get(Bridge)
        DESK.begin(runtime.host, runtime.role("Refund/support")[0], 3)
        end = log.end()
        assert end == 6 and bridge.offset in (None, 0)
    assert bridge.offset == end
    with KnowledgeService.open(tmp_path / "stops" / "kb") as service:
        assert [one.id for one in await service.knowledge.find("Return")] == ["R-1", "R-2", "R-3"]

    # Started again, it goes on from its mark in the knowledge base of the deployment.
    async with Kernel(plugins(desk()), root=tmp_path) as kernel:
        bridge, log = kernel.get(Bridge), kernel.get(Log)
        await until(lambda: bridge.offset == log.end())
        assert (await bridge.position()).set_aside == ()


async def test_bridge_10_a_role_that_may_not_write_its_facts_and_facts_that_do_not_fit_start_nothing(tmp_path: Path) -> None:
    # Each scope that the facts take, and the two of the mark: with one missing, the service refuses when the plugin is mounted.
    for number, missing in enumerate(SCOPES):
        directory = tmp_path / f"without-{number}"
        directory.mkdir()
        await shop(directory / "kb", scopes=tuple(scope for scope in SCOPES if scope != missing))
        kernel = Kernel(plugins(desk()), root=directory)
        with pytest.raises(NotActive, match=missing):
            await kernel.start(strict=True)
        with pytest.raises(NotProvided):
            kernel.get(Runtime)
    # Whoever may write every type may not for that keep a mark.
    (tmp_path / "star").mkdir()
    await shop(tmp_path / "star" / "kb", scopes=("*:*",))
    with pytest.raises(NotActive, match="knowledge.marks:read"):
        await Kernel(plugins(desk()), root=tmp_path / "star").start(strict=True)

    # The role is the one that the entry names.
    (tmp_path / "named").mkdir()
    await shop(tmp_path / "named" / "kb", role="writer")
    with pytest.raises(NotActive):
        await Kernel(plugins(desk()), root=tmp_path / "named").start(strict=True)
    async with Kernel(plugins(desk(**{"as": "writer", "mark": "returns"})), root=tmp_path / "named") as kernel:
        bridge = kernel.get(Bridge)
        assert isinstance(bridge, GatedBridge) and (bridge.role, bridge.name) == ("writer", "returns")
    # The plugin as a deployment file names it, ``bridge``: the same role and mark, and the facts of its entry.
    real = [Entry(id="bridge", name="bridge", config={"facts": FACTS, "as": "writer", "mark": "returns"}) if entry.id == "bridge" else entry for entry in desk()]
    async with Kernel(plugins(real), root=tmp_path / "named") as kernel:
        bridge = kernel.get(Bridge)
        assert type(bridge) is GatedBridge and (bridge.role, bridge.name, bridge.idle) == ("writer", "returns", 0.5)
        assert bridge.facts.for_message("Refund", "Approve")[0].model_dump()["set"] == {"decision": "decision", "label": "label"}
    with pytest.raises(NotActive):
        await Kernel(plugins([Entry(id="bridge", name="bridge", config={"facts": FACTS}) if entry.id == "bridge" else entry for entry in desk()]), root=tmp_path / "named").start(strict=True)

    # Each scope is asked for what takes it: facts with no link take the scope to write the entity all the same.
    (tmp_path / "entity").mkdir()
    await shop(tmp_path / "entity" / "kb", scopes=("Order:read", "knowledge.marks:read", "knowledge.marks:write"))
    only_entities = {"Refund": {"RequestReturn": [{"entity": "Return", "id": "returnId", "set": {"item": "item"}}]}}
    with pytest.raises(NotActive, match="Return:write"):
        await Kernel(plugins(desk(facts=only_entities)), root=tmp_path / "entity").start(strict=True)

    # Facts that do not fit the protocols or the ontology: said when the plugin is mounted.
    for facts, said in (({"Order": {}}, "there is no protocol 'Order'"), ({"Refund": {"Approve": [{"entity": "Ticket", "id": "returnId"}]}}, "the ontology has no entity type 'Ticket'")):
        with pytest.raises(NotActive, match=said):
            await Kernel(plugins(desk(**{"as": "writer", "facts": facts})), root=tmp_path / "named").start(strict=True)
    # And what is no fact at all, where the deployment file is read.
    with pytest.raises(BadEntry, match="the settings of 'bridge'"):
        plugins([Entry(id="bridge", name="bridge", config={"facts": {"Refund": {"Approve": "everything"}}})])
    with pytest.raises(BadEntry, match="the settings of 'bridge'"):
        plugins([Entry(id="bridge", name="bridge", config={})])
    # Without a knowledge service there is no bridge.
    with pytest.raises(Unmet, match="'bridge' needs KnowledgeService"):
        Kernel(plugins([entry for entry in desk() if entry.id != "knowledge"]), root=tmp_path / "named").check()
