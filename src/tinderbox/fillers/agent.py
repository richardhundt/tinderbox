"""A role that a language model fills: the agent harness.

From the outside ``AgentFiller`` is a filler like any other: a turn in, a
transaction out (Richard, 2026-12-02: "From the outside though, you're
still expecting a filled template").  Inside, a turn has two steps, and
each is a run of a Pydantic AI agent:

1. **Work.**  The model reads with its tools and thinks in its own words.
   The run ends when the model answers with no tool call, or at the limits
   of usage that the deployment gave.
2. **Decide.**  One more run on the whole conversation.  The tools are in
   the request and closed, and the answer is held to the JSON Schema of the
   messages that the role can send now.  The answer is one of those
   messages; there is no answer that sends nothing.

Pydantic AI has the loop, the tools, the model and the retries.  What is
here is what Tinderbox adds: the turn as a prompt, the schema of the
decision from flint-lang, the engine as the judge of an answer, and the
tools closed while the model decides.

A tool reads.  The harness cannot check that: a tool that writes breaks
the rule that everything goes by the log, and that is the fault of whoever
gave the tool.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from flint.engine.types import Transaction
from flint.model.protocol import Protocol
from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext, StructuredDict, capture_run_messages
from pydantic_ai.capabilities import AbstractCapability
from ag_ui.core import BaseEvent
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.run import AgentRunResult
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import Tool
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, FunctionToolset, ToolsetTool, WrapperToolset
from pydantic_ai.usage import UsageLimits

from tinderbox.fillers.model import ModelFiller, NoMessage, TurnContext
from tinderbox.fillers.observing import AgUi, Observe, as_json
from tinderbox.fillers.prompts import Prompts
from tinderbox.fillers.turns import Turn, checked, template_of


@dataclass
class ClosedToolset(WrapperToolset[TurnContext]):
    """Tools that the model is shown and cannot call.  The decision has
    them, because the conversation has their calls; a call is answered with
    the ``closed`` prompt, and nothing runs."""

    prompts: Prompts

    async def call_tool(self, name: str, tool_args: dict[str, Any], ctx: RunContext[TurnContext], tool: ToolsetTool[TurnContext]) -> Any:
        raise ModelRetry(self.prompts.closed(ctx.deps))


class AgentFiller(ModelFiller):
    """A filler that a language model drives: it works, then it decides.

    *model* is a model of Pydantic AI, or the name of one.  *brief* is the
    deployment's own words to the model about its role.  *instructions* has
    the instruction of a message under its name, as the head of a protocol
    document has them.  *prompts* are the texts that the model is shown.
    *tools* and *toolsets* are what the model reads with, as Pydantic AI
    takes them.  *limits* bounds the work: at a limit the model decides on
    what it has, and a limit that stops it before it has read or said
    anything is Pydantic AI's ``UsageLimitExceeded``.  With a limit of 0
    requests it decides at once.
    *attempts* is how often the model can answer the decision.  *settings*
    go with each request.  *observe* is told of each thing that the model
    is sent and answers, as *events* makes them: AG-UI's (``observing``).
    *capabilities* are Pydantic AI's, for both runs of a turn: its own way
    to put something around a request to the model or a call of a tool.

    A subclass can change a step: ``context`` (of ``ModelFiller``),
    ``work``, ``decide``, ``output`` and ``accept`` are each one thing, and
    ``ran`` is one run of an agent of Pydantic AI with what it did told.
    """

    def __init__(
        self,
        protocol: Protocol,
        model: Model | str,
        *,
        brief: str = "",
        instructions: Mapping[str, str] | None = None,
        prompts: Prompts | None = None,
        tools: Sequence[Tool[TurnContext] | Callable[..., Any]] = (),
        toolsets: Sequence[AbstractToolset[TurnContext]] | Callable[[], Sequence[AbstractToolset[TurnContext]]] = (),
        limits: UsageLimits | None = None,
        attempts: int = 3,
        settings: ModelSettings | None = None,
        observe: Observe | None = None,
        events: AgUi | None = None,
        capabilities: Sequence[AbstractCapability[TurnContext]] = (),
    ) -> None:
        if attempts < 1:
            raise ValueError("the model answers the decision once or more")
        super().__init__(protocol, brief=brief, instructions=instructions, prompts=prompts)
        self.model = model
        self.limits = limits if limits is not None else UsageLimits(request_limit=8)
        self.attempts = attempts
        self.settings = settings
        self.observe = observe
        self.events = events if events is not None else AgUi()
        self.capabilities = list(capabilities)
        self._own: list[AbstractToolset[TurnContext]] = [FunctionToolset(list(tools))] if len(tools) > 0 else []
        self._toolsets = toolsets
        # The agent has no toolset of its own: each run is given the toolsets of its turn.
        self.worker: Agent[TurnContext, str] = Agent(
            model,
            output_type=str,
            deps_type=TurnContext,
            instructions=self._instructions,
            model_settings=settings,
        )

    def offered(self) -> list[AbstractToolset[TurnContext]]:
        """The toolsets of the filler now: its own tools, and those that
        were given, which may be a function that is asked at each turn.
        A toolset that is offered or withdrawn after the filler was made
        is therefore there, or gone, at the next turn."""
        given = self._toolsets() if callable(self._toolsets) else self._toolsets
        return [*self._own, *given]

    @property
    def has_tools(self) -> bool:
        """Whether the filler has a tool now."""
        return len(self.offered()) > 0

    def context(self, turn: Turn) -> TurnContext:
        """What the prompts and the tools read of *turn*, with the
        toolsets that the role is offered as the turn begins."""
        offered = self.offered()
        return replace(super().context(turn), tools=len(offered) > 0, toolsets=tuple(offered))

    async def __call__(self, turn: Turn) -> Transaction:
        """The transaction of *turn*, or ``NoMessage``."""
        context = self.context(checked(self.protocol, turn))
        try:
            return await self.decide(context, await self.work(context))
        except UnexpectedModelBehavior as error:
            raise NoMessage(turn["role"], str(error)) from error

    def _instructions(self, ctx: RunContext[TurnContext]) -> str:
        return self.prompts.instructions(ctx.deps)

    # -- a run, with what it did told ----------------------------------------------------

    async def ran(self, agent: Agent[TurnContext, Any], context: TurnContext, step: str, prompt: str, **given: Any) -> AgentRunResult[Any]:
        """One run of *agent* for the step *step* of the turn: what
        ``agent.run`` gives.  The run is gone through node by node, as
        ``run`` goes through it, and who observes is told what the model is
        told in the step and what each node shows: what the model is sent,
        and what it answered.  The model is
        asked as it was, and not as a stream."""
        await self.told(context, self.events.started(step, self.prompts.instructions(context)))
        try:
            async with agent.iter(prompt, deps=context, capabilities=self.capabilities or None, **given) as run:
                async for node in run:
                    if Agent.is_model_request_node(node):
                        await self.told(context, self.events.asked(node.request))
                    elif Agent.is_call_tools_node(node):
                        await self.told(context, self.events.answered(node.model_response))
            if run.result is None:
                raise UnexpectedModelBehavior("the run ended with no result")
            return run.result
        finally:
            await self.told(context, self.events.finished(step))

    async def told(self, context: TurnContext, events: Sequence[BaseEvent]) -> None:
        """Tell who observes of *events*, in order."""
        if self.observe is not None:
            for event in events:
                given = self.observe(context.turn, as_json(event))
                if inspect.isawaitable(given):
                    await given

    # -- work --------------------------------------------------------------------------

    async def work(self, context: TurnContext) -> list[ModelMessage]:
        """The model works.  The conversation that it leaves; empty when
        the limits give it no request."""
        if self.limits.request_limit == 0:
            return []
        with capture_run_messages() as messages:
            try:
                await self.ran(
                    self.worker,
                    context,
                    "work",
                    self.prompts.turn(context) + "\n\n" + self.prompts.work(context),
                    usage_limits=self.limits,
                    toolsets=list(context.toolsets) or None,
                )
            except UsageLimitExceeded:
                # The model decides on what it has.  When it has read and said nothing, there is
                # nothing to decide on: the turn failed, and another ask can go well.
                if not any(isinstance(message, ModelResponse) for message in self.settled(messages)):
                    raise
        return self.settled(messages)

    @staticmethod
    def settled(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
        """*messages* without an end that a conversation cannot have: a
        limit can stop a run after the model called its tools and before
        they ran."""
        kept = list(messages)
        while len(kept) > 0:
            last = kept[-1]
            unanswered = isinstance(last, ModelResponse) and any(isinstance(part, ToolCallPart) for part in last.parts)
            if unanswered or (isinstance(last, ModelRequest) and len(last.parts) == 0):
                kept.pop()
            else:
                break
        return kept

    # -- decide ------------------------------------------------------------------------

    async def decide(self, context: TurnContext, history: Sequence[ModelMessage]) -> Transaction:
        """The model decides, on *history*: the message that it sends."""
        prompt = self.prompts.decide(context)
        if len(history) == 0:
            prompt = self.prompts.turn(context) + "\n\n" + prompt
        result = await self.ran(self.decider(context), context, "decide", prompt, message_history=list(history))
        return result.output

    def decider(self, context: TurnContext) -> Agent[TurnContext, Transaction]:
        """The agent of one decision.  It is made for the turn, because
        its output is the turn's messages."""
        agent: Agent[TurnContext, Any] = Agent(
            self.model,
            output_type=self.output(context),
            deps_type=TurnContext,
            instructions=self._instructions,
            toolsets=[ClosedToolset(CombinedToolset(list(context.toolsets)), self.prompts)] if context.tools else None,
            retries=self.attempts - 1,
            model_settings=ModelSettings(**{**(self.settings or {}), "tool_choice": "none"}),
        )
        agent.output_validator(self.accept)
        return agent

    def output(self, context: TurnContext) -> NativeOutput[Any]:
        """What the decision is held to: one schema for each message that
        the role can send now, as flint-lang publishes it, and no other."""
        kinds = [
            StructuredDict(self.schemas.transaction([template])["anyOf"][0], name=offer.label)
            for offer, template in zip(context.offers, context.turn["templates"])
        ]
        return NativeOutput(kinds, name="message")

    def accept(self, ctx: RunContext[TurnContext], given: dict[str, Any]) -> Transaction:
        """*given* as a transaction, when it is a message of the turn and
        the engine accepts it; else the model is told why and asked again."""
        context = ctx.deps
        turn = context.turn
        if set(given) != {"protocol", "message", "keys", "out"}:
            raise ModelRetry(self.prompts.refused(context, 'it is not an object with exactly "protocol", "message", "keys" and "out"'))
        if given["protocol"] != self.protocol.content_hash or template_of(turn, given["message"], given["keys"]) is None:
            said = f"no message that you can send now is {_text(given['message'])} with the keys {_text(given['keys'])}"
            raise ModelRetry(self.prompts.refused(context, said))
        outcome = self.engine.decide(turn["record"], given)
        if outcome["outcome"] != "accepted":
            raise ModelRetry(self.prompts.refused(context, "the engine does not accept it: " + _text(outcome)))
        return given  # type: ignore[return-value]  # the engine accepted it as a transaction


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
