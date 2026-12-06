"""The events that a runtime fires (``firebox.Events``).

    events.on(TurnParked, tell)                 # told of each turn that is parked
    events.on(AgentEvent, recorder.heard)       # told of each thing that an agent does
    events.on(AskEnded, recorder.ended)         # told what came of each ask
    events.on(Asking, around)                   # around each ask of an actor
    events.on(ModelRequesting, around)          # around each request of an agent to its model
    events.on(ToolCalling, around)              # around each tool that an agent calls

The first three are ``Told`` events, and no part of the runtime waits for
an answer from their listeners.  The last three are waterfalls
(``Around``): a listener wraps the ask of an actor, a request of an agent
to its model, or a tool that an agent calls.  Tinderbox does not have such
a listener of its own.  A listener that does not call ``next``, or that
returns something else, changes what the protocol's roles do, and is
responsible for that change (``PRINCIPLES.md``, 13).

``FiresEvents`` fires the last two from inside Pydantic AI.  It is a
Pydantic AI capability, which the plugin ``agent`` passes to the actor.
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

from tinderbox.actors import TurnContext
from tinderbox.host import Asked, Parked, Turn
from firebox import Around, Events, Told


@dataclass(frozen=True)
class TurnParked(Told):
    """A turn was parked, and the runtime does not ask it again until
    somebody acts on it.  The runtime fires this event when the turn is
    parked, and again when a run begins on a log in which the turn is
    parked.  It is fired with ``parallel``, and an error that a listener
    raises ends the run."""

    parked: Parked


@dataclass(frozen=True)
class AgentEvent(Told):
    """Something that an agent did in a turn: *event* is one AG-UI event,
    as JSON.  It is fired with ``parallel``.  An error that a listener
    raises is written to the program's log and does not fail the turn."""

    turn: Turn
    event: Mapping[str, Any]


@dataclass(frozen=True)
class AskEnded(Told):
    """The result of an ask, of an agent or of any other actor.  It is
    fired with ``parallel``, and an error that a listener raises is
    written to the program's log."""

    asked: Asked


@dataclass(frozen=True)
class Asking(Around[Any]):
    """An actor is about to be asked for *turn*, as the role *role*,
    named with its protocol.  It is fired as a waterfall around the ask:
    ``next`` returns what the actor returns, a transaction or ``None``."""

    role: str
    turn: Turn


@dataclass(frozen=True)
class ModelRequesting(Around[ModelResponse]):
    """An agent is about to send a request to its model, in *turn*.
    *request* is Pydantic AI's request context: the conversation, the
    settings, and what the answer is held to.  It is fired as a waterfall
    around the request: ``next`` returns the model's response.  A listener
    that does not call ``next`` answers in the model's place, with a
    ``ModelResponse``."""

    turn: Turn
    request: ModelRequestContext


@dataclass(frozen=True)
class ToolCalling(Around[Any]):
    """An agent is about to run the tool *tool* in *turn*, with
    *arguments* as the tool's schema validated them.  *call* is the id of
    the call.  It is fired as a waterfall around the tool: ``next``
    returns the tool's result.  A listener that does not call ``next``
    answers in the tool's place, and the model receives what the listener
    returns."""

    turn: Turn
    tool: str
    call: str
    arguments: Mapping[str, Any]


@dataclass
class FiresEvents(AbstractCapability[TurnContext]):
    """A capability of Pydantic AI that fires ``ModelRequesting`` and
    ``ToolCalling`` on *events*, each as a waterfall around what Pydantic
    AI would do.  With no listener it does not change anything."""

    events: Events

    async def wrap_model_request(self, ctx: RunContext[TurnContext], *, request_context: ModelRequestContext, handler: WrapModelRequestHandler) -> ModelResponse:
        return await self.events.waterfall(ModelRequesting(ctx.deps.turn, request_context), lambda requesting: handler(requesting.request))

    async def wrap_tool_execute(self, ctx: RunContext[TurnContext], *, call: ToolCallPart, tool_def: ToolDefinition, args: ValidatedToolArgs, handler: WrapToolExecuteHandler) -> Any:
        return await self.events.waterfall(ToolCalling(ctx.deps.turn, call.tool_name, call.tool_call_id, args), lambda calling: handler(dict(calling.arguments)))
