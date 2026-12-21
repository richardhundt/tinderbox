"""The knowledge tools (``docs/tools.md``, TOOL-1 to TOOL-8).  No test
reaches a model: ``Script`` is Pydantic AI's ``FunctionModel``."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from charter.model.protocol import Protocol
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from tools_data import Script, called, calls, says, sends

from tinderbox.actors import AgentActor, TurnContext
from tinderbox.service import KnowledgeService
from tinderbox.tools import DESCRIPTIONS, KnowledgeTools


async def read(tools: KnowledgeTools, context: TurnContext, tool: str, **arguments: Any) -> tuple[str, Any]:
    """How a call ended, and what the model was given."""
    _, part = await called(tools, context, tool, **arguments)
    assert isinstance(part, ToolReturnPart)
    return part.outcome, part.content


async def test_tool_1_there_are_five_tools_and_each_one_reads(service: KnowledgeService, context: TurnContext) -> None:
    tools = KnowledgeTools(service)
    script, _ = await called(tools, context, "knowledge_types")
    shown = {tool.name: tool for tool in script.requests[0][1].function_tools}
    assert sorted(shown) == ["knowledge_find", "knowledge_get", "knowledge_neighbours", "knowledge_search", "knowledge_types"]
    # Each tool says what it is and what each of its arguments is.
    assert shown["knowledge_get"].description == DESCRIPTIONS["get"]
    assert shown["knowledge_get"].parameters_json_schema["properties"]["id"]["description"].startswith("The id of the entity")
    assert shown["knowledge_find"].parameters_json_schema["required"] == ["type"]
    # None writes: after every tool was called, the knowledge base is as it was.
    before = [(one.type, one.id, one.properties) for label in ("Customer", "Order", "Ticket") for one in await service.knowledge.find(label)]
    links = await service.knowledge.links()
    for tool, arguments in (
        ("knowledge_types", {}),
        ("knowledge_get", {"type": "Order", "id": "O-1"}),
        ("knowledge_find", {"type": "Order", "query": {"price": "gt.1"}}),
        ("knowledge_search", {"text": "laces"}),
        ("knowledge_neighbours", {"type": "Order", "id": "O-1", "relationship": "placed_by"}),
    ):
        assert (await read(tools, context, tool, **arguments))[0] == "success"
    assert [(one.type, one.id, one.properties) for label in ("Customer", "Order", "Ticket") for one in await service.knowledge.find(label)] == before
    assert await service.knowledge.links() == links


async def test_tool_2_each_tool_gives_what_the_knowledge_base_has(service: KnowledgeService, context: TurnContext) -> None:
    tools = KnowledgeTools(service)
    assert await read(tools, context, "knowledge_get", type="Order", id="O-1") == (
        "success",
        {"type": "Order", "id": "O-1", "properties": {"item": "Trail Runner shoes, size 44", "order_id": "O-1", "price": "89.90", "status": "delivered"}, "scope": "default"},
    )
    _, found = await read(tools, context, "knowledge_find", type="Order", query={"price": "gt.50", "order": "price.desc", "select": "price"})
    assert found == [{"type": "Order", "id": "O-3", "properties": {"price": "249.00"}, "scope": "default"}, {"type": "Order", "id": "O-1", "properties": {"price": "89.90"}, "scope": "default"}]
    assert [one["id"] for one in (await read(tools, context, "knowledge_find", type="Order"))[1]] == ["O-1", "O-2", "O-3"]
    _, searched = await read(tools, context, "knowledge_search", text="muller")
    assert [(one["entity"]["id"], one["score"]) for one in searched] == [("C-1", 1.0), ("C-2", 0.5)]
    # A search of one type looks in that type alone, and gives no more than the limit.
    assert (await read(tools, context, "knowledge_search", text="muller", type="Order"))[1] == []
    assert [one["entity"]["id"] for one in (await read(tools, context, "knowledge_search", text="muller", limit=1))[1]] == ["C-1"]
    # A text with a mistake in it finds what shares enough of it.
    assert [one["entity"]["id"] for one in (await read(tools, context, "knowledge_search", text="hikng boots", type="Order", limit=1))[1]] == ["O-3"]
    _, placed = await read(tools, context, "knowledge_neighbours", type="Order", id="O-3", relationship="placed_by")
    assert [one["id"] for one in placed] == ["C-2"]
    _, orders = await read(tools, context, "knowledge_neighbours", type="Customer", id="C-1", relationship="placed_by", incoming=True)
    assert [one["id"] for one in orders] == ["O-1", "O-2"]
    # With no limit named, a list gives as many as the tools were made with.
    assert len((await read(KnowledgeTools(service, limit=2), context, "knowledge_find", type="Order"))[1]) == 2
    assert len((await read(KnowledgeTools(service, limit=2), context, "knowledge_find", type="Order", query={"limit": "3"}))[1]) == 3


async def test_tool_3_a_call_is_answered_through_the_scopes_of_the_turns_role_as_they_are_then(service: KnowledgeService, context: TurnContext) -> None:
    tools = KnowledgeTools(service)
    # Support may read orders and customers, and not tickets.
    assert (await read(tools, context, "knowledge_get", type="Ticket", id="T-1")) == ("failed", "no scope lets a caller read Ticket: it takes Ticket:read")
    # A search of no type and the neighbours of an order give what the role may read: the ticket is not among them.
    assert all(one["entity"]["type"] != "Ticket" for one in (await read(tools, context, "knowledge_search", text="laces"))[1])
    assert (await read(tools, context, "knowledge_neighbours", type="Order", id="O-2", relationship="about", incoming=True))[1] == []
    # The same tools in a turn of another role: finance has no scope.
    finance = dataclasses.replace(context, turn={**context.turn, "role": "finance"})
    assert (await read(tools, finance, "knowledge_get", type="Order", id="O-1")) == ("failed", "no scope lets a caller read Order: it takes Order:read")
    assert (await read(tools, finance, "knowledge_types"))[1]["types"] == []
    await service.administration.grant("Refund/finance", "Order:read")
    assert (await read(tools, finance, "knowledge_get", type="Order", id="O-1"))[0] == "success"
    # Each role is told of the types that are its own to read.
    assert [one["label"] for one in (await read(tools, finance, "knowledge_types"))[1]["types"]] == ["Order"]
    assert [one["label"] for one in (await read(tools, context, "knowledge_types"))[1]["types"]] == ["Customer", "Order"]
    # A grant that is taken is gone from the next call, with the same tools.
    await service.administration.revoke("Refund/support", "Order:read")
    assert (await read(tools, context, "knowledge_get", type="Order", id="O-1"))[0] == "failed"
    # A role that the gate does not have any more.
    await service.administration.forget("Refund")
    assert (await read(tools, context, "knowledge_types")) == ("failed", "'Refund/support' is no role any more")


async def test_tool_4_what_may_not_be_read_and_what_is_not_there_is_a_failed_call_and_a_wrong_query_is_tried_again(service: KnowledgeService, context: TurnContext) -> None:
    tools = KnowledgeTools(service)
    assert await read(tools, context, "knowledge_get", type="Order", id="O-9") == ("failed", "there is no Order 'O-9'")
    assert (await read(tools, context, "knowledge_find", type="Ticket"))[0] == "failed"
    for arguments, said in (
        ({"type": "Order", "query": {"price": "100"}}, "Missing operator in filter value: '100'"),
        ({"type": "Order", "query": {"colour": "eq.red"}}, "'colour' is not a property of 'Order'"),
        ({"type": "Order", "query": {"limit": "500"}}, "limit must be between 1 and 100"),
    ):
        outcome, content = await read(tools, context, "knowledge_find", **arguments)
        assert outcome == "retried" and said in str(content), content
    assert (await read(tools, context, "knowledge_search", text="ab"))[0] == "retried"
    # A type that there is not is refused like one that may not be read: the role has no scope for it.
    assert await read(tools, context, "knowledge_find", type="Shop") == ("failed", "no scope lets a caller read Shop: it takes Shop:read")
    # A link that the ontology does not have is no error: there are no neighbours.
    assert await read(tools, context, "knowledge_neighbours", type="Order", id="O-1", relationship="owned_by") == ("success", [])


async def test_tool_5_the_types_are_the_ones_that_the_role_may_read(service: KnowledgeService, context: TurnContext) -> None:
    tools = KnowledgeTools(service)
    _, types = await read(tools, context, "knowledge_types")
    assert [one["label"] for one in types["types"]] == ["Customer", "Order"]
    order = types["types"][1]
    assert order["description"] == "An order of the shop." and {"name": "price", "type": "decimal", "required": True, "identity": False} in order["properties"]
    # A relationship is named when both of its ends may be read, and an enumeration when a readable type uses it.
    assert types["relationships"] == [{"type": "placed_by", "source": "Order", "target": "Customer"}]
    assert sorted(types["enumerations"]) == ["Status", "Tier"] and types["enumerations"]["Tier"] == [{"value": "gold"}, {"value": "plain"}]
    await service.administration.revoke("Refund/support", "Customer:read")
    _, fewer = await read(tools, context, "knowledge_types")
    assert [one["label"] for one in fewer["types"]] == ["Order"] and fewer["relationships"] == [] and sorted(fewer["enumerations"]) == ["Status"]
    await service.administration.revoke("Refund/support", "Order:read")
    assert (await read(tools, context, "knowledge_types"))[1] == {"types": [], "relationships": [], "enumerations": {}}


async def test_tool_6_the_names_and_what_the_model_is_told_of_each_tool_are_the_deployments(service: KnowledgeService, context: TurnContext) -> None:
    tools = KnowledgeTools(service, prefix="shop_", descriptions={"get": "Read one thing of the shop."})
    script, _ = await called(tools, context, "shop_get", type="Order", id="O-1")
    shown = {tool.name: tool.description for tool in script.requests[0][1].function_tools}
    assert sorted(shown) == ["shop_find", "shop_get", "shop_neighbours", "shop_search", "shop_types"]
    assert shown["shop_get"] == "Read one thing of the shop." and shown["shop_find"] == DESCRIPTIONS["find"]
    with pytest.raises(ValueError, match="there is no tool write: the tools are types, get, find, search, neighbours"):
        KnowledgeTools(service, descriptions={"write": "Write something."})


async def test_tool_7_a_subclass_says_which_role_a_call_is_made_as(service: KnowledgeService, context: TurnContext) -> None:
    class AsReader(KnowledgeTools):
        """Every role of the protocol reads as one role outside it."""

        def role(self, ctx: RunContext[TurnContext]) -> str:
            return "reader"

    await service.administration.grant("reader", "Ticket:read")
    tools = AsReader(service)
    assert (await read(tools, context, "knowledge_get", type="Ticket", id="T-1"))[0] == "success"
    assert (await read(tools, context, "knowledge_get", type="Order", id="O-1"))[0] == "failed"


async def test_tool_8_in_the_agent_harness_the_model_reads_while_it_works_and_then_decides(service: KnowledgeService, refund: Protocol, turn: Any) -> None:
    script = Script(
        calls("knowledge_get", type="Order", id="O-1"),
        calls("knowledge_get", type="Ticket", id="T-1"),
        says("The order was delivered and costs 89.90. I may not read the ticket. I approve."),
        sends("Approve", {"decision": "approved", "label": "DHL-RET-R-1"}),
    )
    support = AgentActor(refund, script.model, toolsets=[KnowledgeTools(service)])
    transaction = await support(turn)
    assert transaction["message"] == "Approve" and transaction["out"]["decision"] == "approved"
    # While it worked, the model was given the order, and told that the ticket is not its to read.
    assert len(script.requests) == 4
    returned = [part for message in script.requests[2][0] if isinstance(message, ModelRequest) for part in message.parts if isinstance(part, ToolReturnPart)]
    said: list[tuple[str, Any]] = [(part.outcome, part.content) for part in returned]
    assert [outcome for outcome, _ in said] == ["success", "failed"]
    assert said[0][1]["properties"]["price"] == "89.90" and said[1][1] == "no scope lets a caller read Ticket: it takes Ticket:read"
    # The decision still shows the tools, so that the conversation holds together; the harness has closed them.
    assert [tool.name for tool in script.requests[3][1].function_tools] == ["knowledge_types", "knowledge_get", "knowledge_find", "knowledge_search", "knowledge_neighbours"]
