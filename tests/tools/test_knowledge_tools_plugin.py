"""The knowledge tools as a plugin (``docs/tools.md``, TOOL-9 and
TOOL-10), and the example deployment of the returns desk under
``examples/returns-desk`` with a model of the tests at support.  No test
reaches a model.
"""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from typing import Any

import pytest
import tools_data
from flint.engine import Engine
from pydantic_ai.messages import ToolReturnPart
from tools_data import SHOP, Reads, called

from tinderbox.fillers import TurnContext
from firebox import BadEntry, Entry, Kernel, load, NotActive, NotProvided, patched, plugins
from tinderbox.knowledge import Ontology
from tinderbox.log import SqliteLog
from tinderbox.runtime import Runtime, Toolsets, UnknownRole
from tinderbox.service import KnowledgeService, RoleGone
from tinderbox.tools import KnowledgeTools

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "returns-desk"


def deployment(directory: Path, **tools: Any) -> list[Entry]:
    """The log, the runtime of the returns desk, the knowledge service of
    *directory*, and the knowledge tools with the settings *tools*."""
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="tools_data:QuickRuntime", config={"protocols": [str(EXAMPLE / "refund.protocol.json")]}),
        Entry(id="knowledge", name="knowledge-server", config={"directory": str(directory)}),
        Entry(id="knowledge-tools", name="knowledge-tools", config=tools),
    ]


async def test_tool_9_the_plugin_offers_the_tools_to_the_roles_of_its_entry(service: KnowledgeService, context: TurnContext, tmp_path: Path) -> None:
    entries = deployment(tmp_path / "kb", roles=["Refund/support", "Refund/finance"], prefix="kb_", limit=5, descriptions={"get": "Read one thing."})
    async with Kernel(plugins(entries), root=tmp_path) as kernel:
        toolsets = kernel.get(Toolsets)
        [tools] = toolsets.of("Refund/support")
        # One toolset over the knowledge service of the deployment, made with the settings of the entry.
        assert isinstance(tools, KnowledgeTools) and tools.service is kernel.get(KnowledgeService) and tools.limit == 5
        assert sorted(tools.tools) == ["kb_find", "kb_get", "kb_neighbours", "kb_search", "kb_types"] and tools.tools["kb_get"].description == "Read one thing."
        # To each role that the entry names, and to no other.
        assert toolsets.of("Refund/finance") == [tools] and toolsets.of("Refund/carrier") == []
        # A call through it is answered as the role of the turn may read.
        _, part = await called(tools, context, "kb_get", type="Order", id="O-1")
        read: Any = part.content
        assert isinstance(part, ToolReturnPart) and read["properties"]["item"] == "Trail Runner shoes, size 44"
    # The offer is taken away when the plugin is unmounted.
    assert toolsets.of("Refund/support") == []

    # A role that the runtime does not have is refused when the plugin is mounted, and nothing starts.
    kernel = Kernel(plugins(deployment(tmp_path / "kb", roles=["Refund/support", "Refund/nobody"])), root=tmp_path)
    with pytest.raises(NotActive, match="there is no role 'Refund/nobody'"):
        await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(Runtime)
    # So is a role that the gate does not have: here, a knowledge base into which the protocol was not loaded.
    KnowledgeService.create(tmp_path / "bare", Ontology.model_validate(SHOP)).close()
    kernel = Kernel(plugins(deployment(tmp_path / "bare", roles=["Refund/support"])), root=tmp_path)
    with pytest.raises(NotActive, match="'Refund/support' is no role any more"):
        await kernel.start(strict=True)
    with pytest.raises(NotProvided):
        kernel.get(Toolsets)
    # A description of a tool that there is not is refused, as the tools refuse it; and the entry names its roles.
    with pytest.raises(NotActive, match="there is no tool"):
        await Kernel(plugins(deployment(tmp_path / "kb", roles=["Refund/support"], descriptions={"write": "x"})), root=tmp_path).start(strict=True)
    with pytest.raises(BadEntry, match="the settings of 'knowledge-tools'"):
        plugins(deployment(tmp_path / "kb"))


async def test_tool_10_the_example_deployment_runs_the_returns_desk_with_an_agent_that_reads_the_knowledge_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The example is run from its directory: Python finds ``desk`` and ``deployment`` there.
    monkeypatch.syspath_prepend(str(EXAMPLE))
    shop = importlib.import_module("agent_desk").shop
    # The shop's knowledge base, as ``python deployment.py kb`` makes it.
    (await shop(tmp_path / "kb", 2)).close()
    tools_data.READS = Reads()
    entries = patched(
        load(EXAMPLE / "tinderbox.yml"),
        [
            Entry(id="log", config={"file": str(tmp_path / "desk.sqlite")}),
            Entry(id="state", config={"file": str(tmp_path / "desk.state")}),
            Entry(id="runtime", name="tools_data:QuickRuntime"),
            Entry(id="knowledge", config={"directory": str(tmp_path / "kb")}),
            # The model of the tests in place of the endpoint; everything else of the entry is the example's.
            Entry(id="support", name="tools_data:ReadingSupport"),
            Entry(id="returns", config={"returns": 2, "look": 0.02}),
        ],
    )
    kernel = Kernel(plugins(entries), root=EXAMPLE)
    assert kernel.order() == ["log", "state", "runtime", "knowledge", "knowledge-tools", "bridge", "support", "customer", "carrier", "payments", "finance", "returns"]
    # The example's own plugin ends the run when each return is done.  The run is strict, as the example's command is.
    async with asyncio.timeout(20):
        await kernel.run(strict=True)
    with SqliteLog.open(tmp_path / "desk.sqlite") as log:
        desk = importlib.import_module("desk")
        records = desk.whole(desk.protocol(), log)
        assert sorted(records) == ["R-1", "R-2"] and all(Engine(desk.protocol()).done(record) for record in records.values())
    # The agent read the knowledge base with the tools that were offered to its role, through that role's scopes.
    model = tools_data.READS
    types = next(content for name, content in model.returned if name == "knowledge_types")
    assert sorted(one["label"] for one in types["types"]) == ["Order", "Policy", "Return"]
    policy = next(content for name, content in model.returned if name == "knowledge_get" and content.get("type") == "Policy")
    assert "30 days" in policy["properties"]["text"]
    # What its role may not read, it was told so; the turn went on.
    assert "Ticket" in str(model.returned) + str(model.failed)
    # The bridge of the example wrote the facts of each message to the knowledge base, as the role that the shop granted.
    with KnowledgeService.open(tmp_path / "kb") as service:
        first = (await service.knowledge.get("Return", "R-1")).properties
        assert (first["decision"], first["label"], first["amount"], first["settlement"]) == ("approved", "DHL-RET-R-1", "89.90", "refunded") and "received" in first
        assert sorted((link.source.id, link.target.id) for link in await service.knowledge.links(type="of_order")) == [("R-1", "O-1"), ("R-2", "O-2")]
