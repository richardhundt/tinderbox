"""What the tests of the tools share: the shop, a turn of support, and a
model that answers as a test says."""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from typing import Any

from flint.engine import Engine
from flint.model.protocol import Protocol
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import AbstractToolset

from tinderbox.fillers import TurnContext
from tinderbox.host import StateStore
from tinderbox.log import Log
from tinderbox.runtime import AgentRole, ProtocolRuntime, Runtime

SHOP: dict[str, Any] = {
    "entity_types": [
        {"label": "Customer", "properties": [{"name": "customer_id", "identity": True}, {"name": "name", "required": True}, {"name": "tier", "type": "Tier"}]},
        {
            "label": "Order",
            "description": "An order of the shop.",
            "properties": [
                {"name": "order_id", "identity": True},
                {"name": "item", "required": True},
                {"name": "price", "type": "decimal", "required": True},
                {"name": "status", "type": "Status"},
            ],
        },
        {"label": "Ticket", "properties": [{"name": "ticket_id", "identity": True}, {"name": "text"}]},
    ],
    "relationships": [
        {"type": "placed_by", "source": "Order", "target": "Customer"},
        {"type": "about", "source": "Ticket", "target": "Order"},
    ],
    "enumerations": {"Tier": [{"value": "gold"}, {"value": "plain"}], "Status": [{"value": "delivered"}, {"value": "returned"}]},
}

Reply = ModelResponse | Callable[[AgentInfo], ModelResponse]


class Script:
    """A model that answers with the replies of a test, in order, and
    keeps what each request had."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.requests: list[tuple[list[ModelMessage], AgentInfo]] = []
        self.model = FunctionModel(self._answer)

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.requests.append((list(messages), info))
        reply = self.replies.pop(0)
        return reply(info) if callable(reply) else reply


def says(text: str) -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)])


_NUMBER = itertools.count(1)


def calls(tool: str, **arguments: Any) -> ModelResponse:
    """A reply that calls a tool.  Each call has an id of its own."""
    return ModelResponse(parts=[ToolCallPart(tool, arguments, tool_call_id=f"call-{next(_NUMBER)}")])


def sends(message: str, out: dict[str, Any]) -> Callable[[AgentInfo], ModelResponse]:
    """A reply to a decision: *message*, with its constants copied from
    the schema of the request and *out* supplied."""

    def reply(info: AgentInfo) -> ModelResponse:
        held = info.model_request_parameters.output_object
        assert held is not None
        offered = {one["properties"]["kind"]["const"]: one["properties"]["data"] for one in held.json_schema["properties"]["result"]["anyOf"]}
        properties = offered[message]["properties"]
        keys = {name: schema["const"] for name, schema in properties["keys"]["properties"].items()}
        data = {"protocol": properties["protocol"]["const"], "message": message, "keys": keys, "out": out}
        return says(json.dumps({"result": {"kind": message, "data": data}}))

    return reply


def support_turn(refund: Protocol) -> Any:
    """The turn of support after the customer opened a return.  A turn is
    data; no host is needed to make one."""
    engine = Engine(refund)
    blank = engine.initial_record({})
    values = {"returnId": "R-1", "orderId": "O-1", "item": "Trail Runner shoes, size 44", "reason": "A full size too small"}
    opened = engine.step(blank, Engine.fill(engine.enabled(blank, "customer")[0], values))
    record = engine.apply(blank, engine.receive(blank, engine.sent_message(opened["outcome"])))
    return {"protocol": refund.content_hash, "role": "support", "templates": engine.enabled(record, "support"), "record": record}


async def called(tools: AbstractToolset[TurnContext], context: TurnContext, tool: str, **arguments: Any) -> tuple[Script, ToolReturnPart | RetryPromptPart]:
    """Have a model call one tool in a run of Pydantic AI, as an agent
    does, and give what came back to the model."""
    script = Script(calls(tool, **arguments), says("done"), says("done"))
    result = await Agent(script.model, deps_type=TurnContext, toolsets=[tools]).run("go", deps=context)
    for message in result.all_messages():
        for part in message.parts:
            if isinstance(part, (ToolReturnPart, RetryPromptPart)):
                return script, part
    raise AssertionError("the tool was not called")


# -- a deployment of a test ---------------------------------------------------------


class QuickRuntime(ProtocolRuntime):
    """The runtime plugin, with a short ``idle``: a run that is stopped
    while it waits leaves a thread that waits that long."""

    def runtime(self, log: Log, state: StateStore, protocols: list[Protocol]) -> Runtime:
        return Runtime(log, protocols, state=state, policy=self.policy(), operators=self.config.operators, idle=0.05)


class Reads:
    """A model at support that reads the knowledge base before it
    decides: which types it may read, then the policy of the shop.  Asked
    to decide, it approves a return and refunds it.  It keeps what each
    tool gave it."""

    def __init__(self) -> None:
        self.returned: list[tuple[str, Any]] = []
        self.failed: list[tuple[str, Any]] = []
        self.model = FunctionModel(self._answer)

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        held = info.model_request_parameters.output_object
        if held is None:
            returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
            if len(returns) == 0:
                return calls("knowledge_types")
            if len(returns) == 1:
                return ModelResponse(parts=[ToolCallPart("knowledge_get", {"type": "Policy", "id": "returns"}, tool_call_id="policy"), ToolCallPart("knowledge_get", {"type": "Ticket", "id": "T-1"}, tool_call_id="ticket")])
            self.returned.extend((part.tool_name, part.content) for part in returns)
            self.failed.extend((str(part.tool_name), part.content) for message in messages for part in message.parts if isinstance(part, RetryPromptPart))
            return says("I have read the policy.")
        offered = {one["properties"]["kind"]["const"]: one["properties"]["data"] for one in held.json_schema["properties"]["result"]["anyOf"]}
        message = "Approve" if "Approve" in offered else "Refund"
        keys = {name: schema["const"] for name, schema in offered[message]["properties"]["keys"]["properties"].items()}
        out = {"decision": "approved", "label": f"DHL-RET-{keys['returnId']}"} if message == "Approve" else {"amount": "89.90"}
        return sends(message, out)(info)


READS = Reads()
"""The model of ``ReadingSupport``.  A test that reads it makes it anew
first."""


class ReadingSupport(AgentRole):
    """The agent plugin, with the model of the tests in place of an
    endpoint."""

    def model(self) -> Model | str:
        return READS.model
