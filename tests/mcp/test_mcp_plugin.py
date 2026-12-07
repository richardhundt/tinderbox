"""The plugin ``mcp`` (``docs/mcp.md``, MCP-1 to MCP-7), against a real MCP
server of the tests, ``notes_server``, which the plugin starts as a
process.  No test reaches a model."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from charter.engine import Engine
from mcp_data import HERE, called, deployment, refund, turn_of
from pydantic_ai.messages import ModelMessage, ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from firebox import BadEntry, Kernel, NotActive, plugins
from tinderbox.actors import AgentActor
from tinderbox.runtime import Toolsets, UnknownRoleError


def kernel_of(tmp_path: Path, **mcp: Any) -> Kernel:
    """A kernel whose root is the tests' directory, so that ``python -m notes_server`` finds the server."""
    return Kernel(plugins(deployment(tmp_path, **mcp)), root=HERE)


async def test_mcp_1_the_plugin_offers_the_tools_of_its_server_to_the_roles_of_its_entry(tmp_path: Path) -> None:
    async with kernel_of(tmp_path, roles=["Refund/support", "Refund/finance"], module="notes_server", prefix="notes") as kernel:
        toolsets = kernel.get(Toolsets)
        [tools] = toolsets.of("Refund/support")
        # To each role that the entry names, and to no other.
        assert toolsets.of("Refund/finance") == [tools] and toolsets.of("Refund/carrier") == []
        # Each tool's name begins with the prefix of the entry.
        context = turn_of(refund(), "support", "R-1")
        part = await called(tools, context, "notes_shout", text="hello")
        assert isinstance(part, ToolReturnPart) and part.content == "HELLO"
    # The offer is taken away when the plugin is unmounted.
    assert toolsets.of("Refund/support") == []


async def test_mcp_2_and_3_a_call_reaches_the_server_with_the_protocol_the_role_and_the_keys_of_its_turn(tmp_path: Path) -> None:
    protocol = refund()
    async with kernel_of(tmp_path, roles=["Refund/support", "Refund/finance"], module="notes_server") as kernel:
        [tools] = kernel.get(Toolsets).of("Refund/support")
        part = await called(tools, turn_of(protocol, "support", "R-1"), "whoami")
        assert isinstance(part, ToolReturnPart) and part.content == {"protocol": "Refund", "role": "support", "keys": {"returnId": "R-1"}}
        # Two enactments that are worked at the same time each reach the server with their own keys, and a role with its own name.
        first, second, third = await asyncio.gather(
            called(tools, turn_of(protocol, "support", "R-7"), "whoami"),
            called(tools, turn_of(protocol, "support", "R-8"), "whoami"),
            called(tools, turn_of(protocol, "finance", "R-7"), "whoami"),
        )
        seen: list[Any] = [part.content for part in (first, second, third)]
        assert [(one["role"], one["keys"]) for one in seen] == [("support", {"returnId": "R-7"}), ("support", {"returnId": "R-8"}), ("finance", {"returnId": "R-7"})]


async def test_mcp_2_an_agent_at_the_role_calls_the_server_while_it_works_and_then_decides(tmp_path: Path) -> None:
    protocol = refund()
    # The turn of support after the customer opened the return R-1: a turn as a host makes it.
    engine = Engine(protocol)
    blank = engine.initial_record({})
    values = {"returnId": "R-1", "orderId": "O-1", "item": "Trail Runner shoes, size 44", "reason": "A full size too small"}
    opened = engine.step(blank, Engine.fill(engine.enabled(blank, "customer")[0], values))
    record = engine.apply(blank, engine.receive(blank, engine.sent_message(opened["outcome"])))
    turn: Any = {"protocol": protocol.content_hash, "role": "support", "templates": engine.enabled(record, "support"), "record": record}
    requests: list[list[ModelMessage]] = []

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        requests.append(list(messages))
        held = info.model_request_parameters.output_object
        if held is None:
            # The model works: it calls the server once, and then says that it is done.
            return ModelResponse(parts=[ToolCallPart("notes_whoami", {}, tool_call_id="call-a")]) if len(requests) == 1 else ModelResponse(parts=[TextPart("I know who I am.")])
        # The model decides: it rejects the return.
        offered = {one["properties"]["kind"]["const"]: one["properties"]["data"] for one in held.json_schema["properties"]["result"]["anyOf"]}
        properties = offered["Reject"]["properties"]
        keys = {name: schema["const"] for name, schema in properties["keys"]["properties"].items()}
        data = {"protocol": properties["protocol"]["const"], "message": "Reject", "keys": keys, "out": {"decision": "rejected", "rejection": "worn", "settlement": "none"}}
        return ModelResponse(parts=[TextPart(json.dumps({"result": {"kind": "Reject", "data": data}}))])

    async with kernel_of(tmp_path, roles=["Refund/support"], module="notes_server", prefix="notes") as kernel:
        toolsets = kernel.get(Toolsets)
        given = await AgentActor(protocol, FunctionModel(answer), toolsets=lambda: toolsets.of("Refund/support"))(turn)
    assert given is not None and given["message"] == "Reject"
    # While it worked, the model got from the server what the server had been told of the turn: the turn's own keys.
    returned = [part for messages in requests for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
    assert returned[0].content == {"protocol": "Refund", "role": "support", "keys": {"returnId": "R-1"}}


async def test_mcp_4_a_tool_that_fails_is_a_failed_call_that_the_model_sees(tmp_path: Path) -> None:
    async with kernel_of(tmp_path, roles=["Refund/support"], module="notes_server") as kernel:
        [tools] = kernel.get(Toolsets).of("Refund/support")
        context = turn_of(refund(), "support", "R-1")
        part = await called(tools, context, "broken")
        # The model is told what went wrong, and may call again.
        assert "the disk is full" in str(part.content) and (isinstance(part, RetryPromptPart) or part.outcome == "retried")
        # The server goes on: the next call is answered.
        part = await called(tools, context, "shout", text="still here")
        assert isinstance(part, ToolReturnPart) and part.content == "STILL HERE"


async def test_mcp_5_an_entry_names_one_server_and_roles_that_the_runtime_has(tmp_path: Path) -> None:
    # Two servers, or none, are refused when the deployment is read.
    with pytest.raises(BadEntry, match="names its server by one of url, module and command: this one names url, module"):
        plugins(deployment(tmp_path, roles=["Refund/support"], module="notes_server", url="http://127.0.0.1:1/mcp"))
    with pytest.raises(BadEntry, match="this one names none"):
        plugins(deployment(tmp_path, roles=["Refund/support"]))
    with pytest.raises(BadEntry, match="the command of an mcp entry is empty"):
        plugins(deployment(tmp_path, roles=["Refund/support"], command=[]))
    # A role that the runtime does not have fails the plugin, and a strict start starts nothing.
    with pytest.raises(NotActive, match="'notes' failed: UnknownRoleError") as raised:
        await kernel_of(tmp_path, roles=["Refund/nobody"], module="notes_server").start(strict=True)
    assert isinstance(raised.value.__cause__, UnknownRoleError)
    # So does a server that cannot be started.
    with pytest.raises(NotActive, match="'notes' failed"):
        await kernel_of(tmp_path, roles=["Refund/support"], module="no_such_server", timeout=5).start(strict=True)


async def test_mcp_6_a_server_that_the_plugin_starts_ends_with_the_plugin(tmp_path: Path) -> None:
    async with kernel_of(tmp_path, roles=["Refund/support"], command=[sys.executable, "-m", "notes_server"]) as kernel:
        [tools] = kernel.get(Toolsets).of("Refund/support")
        part = await called(tools, turn_of(refund(), "support", "R-1"), "process")
        assert isinstance(part, ToolReturnPart)
        server = int(str(part.content))
        assert server != os.getpid()
        os.kill(server, 0)
    # The process has ended soon after the plugin was unmounted.
    deadline = time.monotonic() + 10
    while True:
        try:
            os.kill(server, 0)
        except ProcessLookupError:
            break
        assert time.monotonic() < deadline, "the server is still running"
        await asyncio.sleep(0.05)


async def test_mcp_7_a_server_that_the_plugin_starts_has_the_environment_of_its_entry_and_not_the_deployments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TINDERBOX_TEST_SECRET", "of the deployment")
    async with kernel_of(tmp_path, roles=["Refund/support"], module="notes_server", env={"NOTES_DATA": "/somewhere"}) as kernel:
        [tools] = kernel.get(Toolsets).of("Refund/support")
        context = turn_of(refund(), "support", "R-1")
        given = await called(tools, context, "variable", name="NOTES_DATA")
        kept = await called(tools, context, "variable", name="TINDERBOX_TEST_SECRET")
        assert isinstance(given, ToolReturnPart) and given.content == "/somewhere"
        assert isinstance(kept, ToolReturnPart) and kept.content == ""
    # The same holds for an entry that names no variable at all.
    async with kernel_of(tmp_path, roles=["Refund/support"], module="notes_server") as kernel:
        [tools] = kernel.get(Toolsets).of("Refund/support")
        kept = await called(tools, turn_of(refund(), "support", "R-1"), "variable", name="TINDERBOX_TEST_SECRET")
        assert isinstance(kept, ToolReturnPart) and kept.content == ""


async def test_mcp_subclass_config_and_env_hook(tmp_path: Path) -> None:
    from firebox import Context, Kernel, Plugin
    from tinderbox.mcp import McpConfig, McpTools

    class NotesPath:
        def __init__(self, path: str) -> None:
            self.path = path

    class Provider(Plugin):
        provides = (NotesPath,)

        async def mount(self, ctx: Context) -> None:
            ctx.provide(NotesPath, NotesPath("/from-service"))

    class CustomConfig(McpConfig):
        extra_tag: str = "default"

    class CustomMcp(McpTools[CustomConfig]):
        needs = (Toolsets, NotesPath)

        def env(self, ctx: Context) -> dict[str, str]:
            return {**super().env(ctx), "NOTES_DATA": ctx.get(NotesPath).path, "NOTES_TAG": self.config.extra_tag}

    assert CustomMcp.Config is CustomConfig
    built = CustomMcp(CustomConfig.model_validate({"roles": ["Refund/support"], "module": "notes_server", "extra_tag": "v1"}))
    mounted = plugins(deployment(tmp_path, roles=["Refund/support"], module="notes_server"))
    mounted["provider"] = Provider()
    mounted["notes"] = built
    async with Kernel(mounted, root=HERE) as kernel:
        [tools] = kernel.get(Toolsets).of("Refund/support")
        context = turn_of(refund(), "support", "R-1")
        data = await called(tools, context, "variable", name="NOTES_DATA")
        tag = await called(tools, context, "variable", name="NOTES_TAG")
        assert isinstance(data, ToolReturnPart) and data.content == "/from-service"
        assert isinstance(tag, ToolReturnPart) and tag.content == "v1"


def test_mcp_tools_inherits_needs_across_subclasses() -> None:
    """Subclasses of ``McpTools`` declaring extra ``needs`` automatically retain
    ``Toolsets`` and any parent subclass ``needs`` without duplicates."""
    from tinderbox.mcp import McpConfig, McpTools
    from tinderbox.runtime import Toolsets

    class ExtraA:
        pass

    class ExtraB:
        pass

    class ChildMcp(McpTools[McpConfig]):
        needs = (ExtraA,)

    class GrandChildMcp(ChildMcp):
        needs = (ExtraB,)

    class ExplicitMcp(McpTools[McpConfig]):
        needs = (Toolsets, ExtraA)

    assert ChildMcp.needs == (Toolsets, ExtraA)
    assert GrandChildMcp.needs == (Toolsets, ExtraA, ExtraB)
    assert ExplicitMcp.needs == (Toolsets, ExtraA)
