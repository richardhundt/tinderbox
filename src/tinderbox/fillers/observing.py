"""What an agent does in a turn, told as it happens.

A filler that a model drives is handed an ``Observe``: a function that is
called with the turn and one event, for each thing that the model was
sent and each thing that it answered.  An event is one of AG-UI's, as
JSON: the words that a page for agents already reads.

    async def heard(turn: Turn, event: Mapping[str, Any]) -> None: ...
    support = AgentFiller(protocol, model, observe=heard)

``AgUi`` makes the events.  A text is three events, a start, the whole
text and an end, because that is AG-UI's form; nothing is sent letter by
letter, so a model is asked as it was before, and not as a stream.

What is told is how a message came to be.  Nothing is decided from it
(``docs/trajectory.md``).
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

from tinderbox.fillers.turns import Turn

Observe = Callable[[Turn, Mapping[str, Any]], Awaitable[None] | None]
"""Who is told of each thing that an agent does in a turn: the turn, and
one event of AG-UI as JSON.  It may be a coroutine function, and is
awaited then: the model is asked again when it has been told."""

REFUSED = "refused"
"""The name of the custom event for a decision that the engine did not
accept: its value has ``why``, what the model was told."""


def as_json(event: BaseEvent) -> dict[str, Any]:
    """*event* as it goes over the wire: AG-UI's names, and no member
    that has no value."""
    return event.model_dump(mode="json", by_alias=True, exclude_none=True)


class AgUi:
    """The events of AG-UI for what a run of Pydantic AI shows, one
    method for each thing that a subclass might say otherwise."""

    def started(self, step: str, instructions: str = "") -> list[BaseEvent]:
        """A step of the turn begins, ``work`` or ``decide``, with what
        the model is told in it."""
        return [StepStartedEvent(step_name=step), *self.text("system", instructions)]

    def finished(self, step: str) -> list[BaseEvent]:
        """A step of the turn ended, however it ended."""
        return [StepFinishedEvent(step_name=step)]

    def asked(self, request: ModelRequest) -> list[BaseEvent]:
        """What the model is sent: at the start of a step what it is
        asked, then the result of each tool that it called, and what it is
        told when its decision was refused."""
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
        """What the model answered: what it wrote, what it thought when
        the model says so, and each tool that it calls."""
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
        """One whole text."""
        message = self.identifier()
        return [TextMessageStartEvent(message_id=message, role=role), TextMessageContentEvent(message_id=message, delta=text), TextMessageEndEvent(message_id=message)] if text else []

    def thought(self, text: str) -> list[BaseEvent]:
        """What the model thought before it answered."""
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
        """A tool that the model calls, with its arguments."""
        arguments = call.args if isinstance(call.args, str) else json.dumps(call.args or {}, ensure_ascii=False)
        return [
            ToolCallStartEvent(tool_call_id=call.tool_call_id, tool_call_name=call.tool_name),
            ToolCallArgsEvent(tool_call_id=call.tool_call_id, delta=arguments),
            ToolCallEndEvent(tool_call_id=call.tool_call_id),
        ]

    def result(self, call: str, content: str) -> list[BaseEvent]:
        """What a tool gave, or why its call did not go through."""
        return [ToolCallResultEvent(message_id=self.identifier(), tool_call_id=call, content=content, role="tool")]

    def refused(self, why: str) -> list[BaseEvent]:
        """A decision that the engine did not accept, and what the model
        was told."""
        return [CustomEvent(name=REFUSED, value={"why": why})]

    def identifier(self) -> str:
        """A name for one text or one result, which no other has."""
        return uuid.uuid4().hex
