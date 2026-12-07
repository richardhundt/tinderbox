"""Real-time AG-UI event reporting for agent turns.

Model-driven actors accept an ``Observe`` callback that receives ``(turn, event)``
for each model request and response part, serialized as AG-UI JSON::

    async def heard(turn: Turn, event: Mapping[str, Any]) -> None: ...
    support = AgentActor(protocol, model, observe=heard)

``AgUi`` constructs the events. Each message string is emitted as a
start/content/end triplet to conform to AG-UI's schema rather than streamed
token by token, so the actor invokes the model without streaming.

Events record how a message was produced; Tinderbox makes no control-flow
decisions from them (see ``docs/trajectory.md``).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Literal

from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    ReasoningEndEvent,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    ReasoningStartEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from pydantic_ai.messages import ModelRequest, ModelResponse, RetryFeedbackPart, RetryPromptPart, TextPart, ThinkingPart, ToolCallPart, ToolReturnPart, UserPromptPart

from tinderbox.actors.turns import Turn

Observe = Callable[[Turn, Mapping[str, Any]], Awaitable[None] | None]
"""Callback invoked with ``(turn, event_json)`` for each emitted AG-UI event.

May be synchronous or asynchronous; async callbacks are awaited before the
actor issues the next model call.
"""

REFUSED = "refused"
"""Custom AG-UI event name emitted when the engine rejects a candidate decision.

Its ``value`` payload contains ``{"why": <reason>}``, matching the feedback
sent back to the model.
"""

HARNESS = "harness"
"""Custom AG-UI event name emitted once per turn identifying the active harness configuration."""

USAGE = "usage"
"""Custom AG-UI event name emitted at the end of a step with token, request, and tool-call counts."""


def as_json(event: BaseEvent) -> dict[str, Any]:
    """Serialize ``event`` to wire-format JSON using AG-UI aliases and omitting ``None`` fields."""
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


class AgUi:
    """Translates Pydantic AI run requests and responses into AG-UI events.

    Subclass hooks:
        Each event category has a dedicated method (``step_started``,
        ``step_finished``, ``request_events``, ``response_events``,
        ``text_events``, ``reasoning_events``, ``tool_call_events``,
        ``tool_result_event``, ``rejection_event``, ``identifier``) so
        subclasses can customize reporting.
    """

    def step_started(self, step: str, instructions: str = "") -> list[BaseEvent]:
        """Return step-start and system-instruction events for ``step`` (``"work"`` or ``"decide"``)."""
        return [StepStartedEvent(step_name=step), *self.text_events("system", instructions)]

    def step_finished(self, step: str) -> list[BaseEvent]:
        """Return the step-finished event for ``step``, regardless of how it terminated."""
        return [StepFinishedEvent(step_name=step)]

    def request_events(self, request: ModelRequest) -> list[BaseEvent]:
        """Translate a ``ModelRequest`` (user prompt, tool returns, and retry feedback) into AG-UI events."""
        events: list[BaseEvent] = []
        for part in request.parts:
            if isinstance(part, UserPromptPart):
                events += self.text_events("user", part.content if isinstance(part.content, str) else str(part.content))
            elif isinstance(part, ToolReturnPart):
                events += self.tool_result_event(part.tool_call_id, part.model_response_str())
            elif isinstance(part, RetryFeedbackPart):
                events += self.rejection_event(part.model_response())
            elif isinstance(part, RetryPromptPart):
                # Legacy Pydantic AI retry part: a retry without a tool_name represents a rejected output.
                events += self.rejection_event(part.model_response()) if part.tool_name is None else self.tool_result_event(part.tool_call_id, part.model_response())
        return events

    def response_events(self, response: ModelResponse) -> list[BaseEvent]:
        """Translate a ``ModelResponse`` (assistant text, reasoning, and tool calls) into AG-UI events."""
        events: list[BaseEvent] = []
        for part in response.parts:
            if isinstance(part, TextPart):
                events += self.text_events("assistant", part.content)
            elif isinstance(part, ThinkingPart):
                events += self.reasoning_events(part.content)
            elif isinstance(part, ToolCallPart):
                events += self.tool_call_events(part)
        return events

    def text_events(self, role: Literal["system", "user", "assistant"], text: str) -> list[BaseEvent]:
        """Wrap a complete non-empty message string as start, content, and end AG-UI events."""
        message = self.identifier()
        return [TextMessageStartEvent(message_id=message, role=role), TextMessageContentEvent(message_id=message, delta=text), TextMessageEndEvent(message_id=message)] if text else []

    def reasoning_events(self, text: str) -> list[BaseEvent]:
        """Wrap a non-empty model reasoning string as AG-UI reasoning lifecycle events."""
        message = self.identifier()
        if not text:
            return []
        return [
            ReasoningStartEvent(message_id=message),
            ReasoningMessageStartEvent(message_id=message, role="reasoning"),
            ReasoningMessageContentEvent(message_id=message, delta=text),
            ReasoningMessageEndEvent(message_id=message),
            ReasoningEndEvent(message_id=message),
        ]

    def tool_call_events(self, call: ToolCallPart) -> list[BaseEvent]:
        """Translate a ``ToolCallPart`` and its arguments into AG-UI tool-call lifecycle events."""
        arguments = call.args if isinstance(call.args, str) else json.dumps(call.args or {}, ensure_ascii=False)
        return [
            ToolCallStartEvent(tool_call_id=call.tool_call_id, tool_call_name=call.tool_name),
            ToolCallArgsEvent(tool_call_id=call.tool_call_id, delta=arguments),
            ToolCallEndEvent(tool_call_id=call.tool_call_id),
        ]

    def tool_result_event(self, call: str, content: str) -> list[BaseEvent]:
        """Return a ``ToolCallResultEvent`` for a tool return value or failure message."""
        return [ToolCallResultEvent(message_id=self.identifier(), tool_call_id=call, content=content, role="tool")]

    def rejection_event(self, why: str) -> list[BaseEvent]:
        """Return a ``REFUSED`` custom event carrying the rejection feedback sent to the model."""
        return [CustomEvent(name=REFUSED, value={"why": why})]

    def harness_event(self, metadata: Mapping[str, Any]) -> list[BaseEvent]:
        """Return a ``HARNESS`` custom event recording harness identity and provenance for the turn."""
        return [CustomEvent(name=HARNESS, value=dict(metadata))]

    def usage_event(self, step: str, usage: Mapping[str, Any]) -> list[BaseEvent]:
        """Return a ``USAGE`` custom event recording token, request, and tool-call usage for ``step``."""
        return [CustomEvent(name=USAGE, value={"step": step, **usage})]

    def identifier(self) -> str:
        """Return a unique hex identifier for a message or tool result event."""
        return uuid.uuid4().hex
