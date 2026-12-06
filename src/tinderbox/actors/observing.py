"""What an agent does in a turn, reported as it happens.

An actor that a model drives is handed an ``Observe``: a function that is
called with the turn and one event, for each thing that the model was
sent and each thing that it answered.  An event is an AG-UI event, as
JSON, which is the format that a page for agents already reads.

    async def heard(turn: Turn, event: Mapping[str, Any]) -> None: ...
    support = AgentActor(protocol, model, observe=heard)

``AgUi`` makes the events.  A text becomes three events, a start, the
whole text and an end, because that is AG-UI's form.  The events do not
carry the text letter by letter, so the actor calls the model as before,
without streaming.

The events report how a message came about.  Tinderbox does not decide
anything from them (``docs/trajectory.md``).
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
"""The function that is called for each thing that an agent does in a
turn, with the turn and one AG-UI event as JSON.  It may be a coroutine
function, and the actor then awaits it, so the model is called again only
after the function has returned."""

REFUSED = "refused"
"""The name of the custom event for a decision that the engine did not
accept.  The event's value has ``why``, the text that the model was
told."""


def as_json(event: BaseEvent) -> dict[str, Any]:
    """*event* as it goes over the wire: with AG-UI's names, and without
    the members that have no value."""
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


class AgUi:
    """Makes the AG-UI events for what a Pydantic AI run shows.  It has
    one method for each kind of thing, so that a subclass can override how
    that thing is reported."""

    def started(self, step: str, instructions: str = "") -> list[BaseEvent]:
        """The events for the start of a step of the turn, ``work`` or
        ``decide``, with the instructions that the model is given in that
        step."""
        return [StepStartedEvent(step_name=step), *self.text("system", instructions)]

    def finished(self, step: str) -> list[BaseEvent]:
        """The event for the end of a step of the turn, however the step
        ended."""
        return [StepFinishedEvent(step_name=step)]

    def asked(self, request: ModelRequest) -> list[BaseEvent]:
        """The events for what the model is sent: at the start of a step,
        the prompt; then the result of each tool that the model called, and
        the text that the model is told when its decision was refused."""
        events: list[BaseEvent] = []
        for part in request.parts:
            if isinstance(part, UserPromptPart):
                events += self.text("user", part.content if isinstance(part.content, str) else str(part.content))
            elif isinstance(part, ToolReturnPart):
                events += self.result(part.tool_call_id, part.model_response_str())
            elif isinstance(part, RetryFeedbackPart):
                events += self.refused(part.model_response())
            elif isinstance(part, RetryPromptPart):
                # What Pydantic AI had before it told the two apart: a retry of no tool call is a refused answer.
                events += self.refused(part.model_response()) if part.tool_name is None else self.result(part.tool_call_id, part.model_response())
        return events

    def answered(self, response: ModelResponse) -> list[BaseEvent]:
        """The events for what the model answered: the text that it wrote,
        its reasoning when the model returns it, and each tool that it
        calls."""
        events: list[BaseEvent] = []
        for part in response.parts:
            if isinstance(part, TextPart):
                events += self.text("assistant", part.content)
            elif isinstance(part, ThinkingPart):
                events += self.thought(part.content)
            elif isinstance(part, ToolCallPart):
                events += self.called(part)
        return events

    def text(self, role: Literal["system", "user", "assistant"], text: str) -> list[BaseEvent]:
        """The events for one whole text."""
        message = self.identifier()
        return [TextMessageStartEvent(message_id=message, role=role), TextMessageContentEvent(message_id=message, delta=text), TextMessageEndEvent(message_id=message)] if text else []

    def thought(self, text: str) -> list[BaseEvent]:
        """The events for what the model thought before it answered."""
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

    def called(self, call: ToolCallPart) -> list[BaseEvent]:
        """The events for a tool call of the model, with its arguments."""
        arguments = call.args if isinstance(call.args, str) else json.dumps(call.args or {}, ensure_ascii=False)
        return [
            ToolCallStartEvent(tool_call_id=call.tool_call_id, tool_call_name=call.tool_name),
            ToolCallArgsEvent(tool_call_id=call.tool_call_id, delta=arguments),
            ToolCallEndEvent(tool_call_id=call.tool_call_id),
        ]

    def result(self, call: str, content: str) -> list[BaseEvent]:
        """The event for what a tool returned, or for why its call
        failed."""
        return [ToolCallResultEvent(message_id=self.identifier(), tool_call_id=call, content=content, role="tool")]

    def refused(self, why: str) -> list[BaseEvent]:
        """The event for a decision that the engine did not accept, with
        the text that the model was told."""
        return [CustomEvent(name=REFUSED, value={"why": why})]

    def identifier(self) -> str:
        """A unique id for one text or one result."""
        return uuid.uuid4().hex
