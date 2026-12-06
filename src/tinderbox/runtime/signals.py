"""Runtime event types emitted on `firebox.Events`.

    events.on(TurnParked, tell)                             # notified when a turn is parked
    events.on(AgentEvent, recorder.on_agent_event)          # notified of each agent activity event
    events.on(DispatchFinished, recorder.on_dispatch_finished)  # notified of each dispatch outcome
    events.on(Dispatching, around)                          # waterfall around each actor dispatch
    events.on(ModelRequesting, around)                      # waterfall around each agent LLM request
    events.on(ToolCalling, around)                          # waterfall around each agent tool execution

The first three are `Told` notifications: the runtime expects no return value
from their listeners. The last three are `Around` waterfalls wrapping an actor
dispatch, an agent's LLM request, or a tool call. Tinderbox registers no
built-in waterfall listeners; any listener that skips `next` or alters the
return value changes protocol behavior and is responsible for that change
(`PRINCIPLES.md`, 13).

`RuntimeEventsCapability` is the Pydantic AI capability passed by the `agent`
plugin to emit `ModelRequesting` and `ToolCalling` from inside Pydantic AI.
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
from tinderbox.host import DispatchResult, Parked, Turn
from firebox import Around, Events, Told


@dataclass(frozen=True)
class TurnParked(Told):
    """Notification emitted when a turn is parked and awaits operator release.

    Fired both when a turn is parked and on startup for turns already parked in
    the log. Dispatched via `parallel`; exceptions raised by listeners terminate
    `Runtime.run`.
    """

    parked: Parked


@dataclass(frozen=True)
class AgentEvent(Told):
    """Notification carrying a single JSON-serialized AG-UI `event` emitted by an agent in `turn`.

    Dispatched via `parallel`; listener exceptions are logged to the application
    logger and do not fail the turn.
    """

    turn: Turn
    event: Mapping[str, Any]


@dataclass(frozen=True)
class DispatchFinished(Told):
    """Notification carrying the `DispatchResult` outcome of any actor dispatch (agent or otherwise).

    Dispatched via `parallel`; listener exceptions are logged to the application
    logger.
    """

    result: DispatchResult


@dataclass(frozen=True)
class Dispatching(Around[Any]):
    """Waterfall fired around an actor dispatch for protocol-qualified `role` and `turn`.

    Calling `next` invokes the actor and returns a transaction or `None`.
    """

    role: str
    turn: Turn


@dataclass(frozen=True)
class ModelRequesting(Around[ModelResponse]):
    """Waterfall fired around an agent's LLM request during `turn`.

    `request` is Pydantic AI's `ModelRequestContext` (conversation, settings,
    and output constraints). Calling `next` sends the request and returns the
    `ModelResponse`; omitting `next` substitutes a `ModelResponse` in place of
    the model.
    """

    turn: Turn
    request: ModelRequestContext


@dataclass(frozen=True)
class ToolCalling(Around[Any]):
    """Waterfall fired around an agent executing `tool` during `turn`.

    `arguments` holds the schema-validated tool arguments and `call` is the
    tool call ID. Calling `next` executes the tool and returns its result;
    omitting `next` returns the listener's value directly to the model.
    """

    turn: Turn
    tool: str
    call: str
    arguments: Mapping[str, Any]


@dataclass
class RuntimeEventsCapability(AbstractCapability[TurnContext]):
    """Pydantic AI capability emitting `ModelRequesting` and `ToolCalling` waterfalls on `events`.

    Acts as a no-op pass-through when no listeners are registered.
    """

    events: Events

    async def wrap_model_request(self, ctx: RunContext[TurnContext], *, request_context: ModelRequestContext, handler: WrapModelRequestHandler) -> ModelResponse:
        return await self.events.waterfall(ModelRequesting(ctx.deps.turn, request_context), lambda requesting: handler(requesting.request))

    async def wrap_tool_execute(self, ctx: RunContext[TurnContext], *, call: ToolCallPart, tool_def: ToolDefinition, args: ValidatedToolArgs, handler: WrapToolExecuteHandler) -> Any:
        return await self.events.waterfall(ToolCalling(ctx.deps.turn, call.tool_name, call.tool_call_id, args), lambda calling: handler(dict(calling.arguments)))
