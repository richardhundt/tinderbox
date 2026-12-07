"""What the tests of the plugin ``mcp`` share: a deployment with the
returns desk, a turn of support, and a model of the tests that calls one
tool."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any

import charter.document
from charter.model.protocol import Protocol
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import AbstractToolset

from firebox import Entry
from tinderbox.actors import TurnContext
from tinderbox.host import StateStore
from tinderbox.log import Log
from tinderbox.runtime import ProtocolRuntime, Runtime

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DOCUMENT = ROOT / "examples" / "returns-desk" / "refund.protocol.json"

_NUMBER = itertools.count(1)


class QuickRuntime(ProtocolRuntime):
    """The runtime plugin, with a short ``idle``: a run that is stopped
    while it waits leaves a thread that waits that long."""

    def runtime(self, log: Log, state: StateStore, protocols: list[Protocol]) -> Runtime:
        return Runtime(log, protocols, state=state, policy=self.policy(), idle=0.05)


def refund() -> Protocol:
    return charter.document.load(json.loads(DOCUMENT.read_text(encoding="utf-8")))


def deployment(directory: Path, **mcp: Any) -> list[Entry]:
    """The log, the runtime of the returns desk, and an ``mcp`` entry with the settings *mcp*."""
    return [
        Entry(id="log", name="sqlite-log", config={"file": str(directory / "desk.sqlite")}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="mcp_data:QuickRuntime", config={"protocols": [str(DOCUMENT)]}),
        Entry(id="notes", name="mcp", config=mcp),
    ]


def turn_of(protocol: Protocol, role: str, return_id: str) -> TurnContext:
    """What a tool is handed in a turn of *role* in the enactment of *return_id*."""
    turn: Any = {"protocol": protocol.content_hash, "role": role, "templates": [], "record": {"protocol": protocol.content_hash, "seed": {}, "entry": {"returnId": return_id}, "cells": []}}
    return TurnContext(protocol=protocol, turn=turn, brief="", offers=[], tools=True)


async def called(tools: AbstractToolset[TurnContext], context: TurnContext, tool: str, **arguments: Any) -> ToolReturnPart | RetryPromptPart:
    """Have a model call one tool in a run of Pydantic AI, as an agent
    does, and give what came back to the model."""
    replies = [ModelResponse(parts=[ToolCallPart(tool, arguments, tool_call_id=f"call-{next(_NUMBER)}")]), ModelResponse(parts=[TextPart("done")]), ModelResponse(parts=[TextPart("done")])]

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return replies.pop(0)

    result = await Agent(FunctionModel(answer), deps_type=TurnContext, toolsets=[tools]).run("go", deps=context)
    for message in result.all_messages():
        for part in message.parts:
            if isinstance(part, (ToolReturnPart, RetryPromptPart)):
                return part
    raise AssertionError("the tool was not called")
