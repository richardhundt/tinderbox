"""The events that a runtime fires (``tinderbox.kernel.Events``).

    events.on(TurnParked, tell)                 # told of each turn that is parked
    events.on(AgentEvent, recorder.heard)       # told of each thing that an agent does
    events.on(AskEnded, recorder.ended)         # told what came of each ask
    events.on(Asking, around)                   # around each ask of a filler
    events.on(ModelRequesting, around)          # around each request of an agent to its model
    events.on(ToolCalling, around)              # around each tool that an agent calls

The first three tell (``Told``), and nothing of the runtime's waits on an
answer.  The last three are waterfalls (``Around``): a listener is around the ask of a filler,
around a request of an agent to its model, or around a tool that an agent
calls.  Tinderbox has no such listener of its own.  One that does not go
on, or that hands back something else, changes what the protocol's roles
do, and answers for it (``PRINCIPLES.md``, 13).

``FiresEvents`` is what carries the last two out of Pydantic AI: a
capability of its, which the plugin of an agent gives the filler.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, ValidatedToolArgs, WrapModelRequestHandler, WrapToolExecuteHandler
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import ToolDefinition

from tinderbox.fillers import TurnContext
from tinderbox.host import Asked, Parked, Turn
from tinderbox.kernel import Around, Events, Told


@dataclass(frozen=True)
class TurnParked(Told):
    """A turn was parked: nobody asks it again until somebody acts.  It is
    fired when the turn is parked, and again when a run begins on a log
    in which the turn is parked.  Fired with ``parallel``; what a listener
    raises ends the run."""

    parked: Parked


@dataclass(frozen=True)
class AgentEvent(Told):
    """Something that an agent did in a turn: *event* is one of AG-UI's
    events, as JSON.  Fired with ``parallel``; what a listener raises is
    written to the log of the program and fails no turn."""

    turn: Turn
    event: Mapping[str, Any]


@dataclass(frozen=True)
class AskEnded(Told):
    """What came of an ask, of an agent or of any other filler.  Fired
    with ``parallel``; what a listener raises is written to the log of the
    program."""

    asked: Asked


@dataclass(frozen=True)
class Asking(Around[Any]):
    """A filler is about to be asked for *turn*, as the role *role* by
    the name of its protocol.  Fired as a waterfall around the ask:
    ``next`` gives what the filler returns, a transaction or ``None``."""

    role: str
    turn: Turn


@dataclass(frozen=True)
class ModelRequesting(Around[ModelResponse]):
    """An agent is about to ask its model, in *turn*.  *request* is
    Pydantic AI's: the conversation, the settings, and what the answer is
    held to.  Fired as a waterfall around the request: ``next`` gives the
    model's response.  A listener that does not go on answers in the
    model's place, with a ``ModelResponse``."""

    turn: Turn
    request: ModelRequestContext


@dataclass(frozen=True)
class ToolCalling(Around[Any]):
    """An agent is about to run the tool *tool* in *turn*, with
    *arguments* that the tool's schema took; *call* is the id of the call.
    Fired as a waterfall around the tool: ``next`` gives what the tool
    gave.  A listener that does not go on answers in the tool's place:
    what it returns is what the model is told."""

    turn: Turn
    tool: str
    call: str
    arguments: Mapping[str, Any]


@dataclass
class FiresEvents(AbstractCapability[TurnContext]):
    """A capability of Pydantic AI that fires ``ModelRequesting`` and
    ``ToolCalling`` on *events*, each as a waterfall around what Pydantic
    AI would do.  With no listener it changes nothing."""

    events: Events

    async def wrap_model_request(self, ctx: RunContext[TurnContext], *, request_context: ModelRequestContext, handler: WrapModelRequestHandler) -> ModelResponse:
        return await self.events.waterfall(ModelRequesting(ctx.deps.turn, request_context), lambda requesting: handler(requesting.request))

    async def wrap_tool_execute(self, ctx: RunContext[TurnContext], *, call: ToolCallPart, tool_def: ToolDefinition, args: ValidatedToolArgs, handler: WrapToolExecuteHandler) -> Any:
        return await self.events.waterfall(ToolCalling(ctx.deps.turn, call.tool_name, call.tool_call_id, args), lambda calling: handler(dict(calling.arguments)))
