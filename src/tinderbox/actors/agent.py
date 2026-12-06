"""A role that a language model acts as: the agent harness.

From the outside, ``AgentActor`` is an actor like any other: it takes a
turn and returns a transaction (Richard, 2026-12-02: "From the outside
though, you're still expecting a filled template").  Inside, a turn has
two steps, and each step is a run of a Pydantic AI agent:

1. **Work.**  The model reads with its tools and thinks in its own words.
   The run ends when the model answers without a tool call, or when it
   reaches a usage limit that the deployment set.
2. **Decide.**  One more run, on the whole conversation.  The request
   still lists the tools, but they are closed.  The answer is constrained
   to the JSON Schema of the messages that the role can send now, so the
   answer is one of those messages.  Every possible answer sends a
   message.

Pydantic AI provides the loop, the tools, the model and the retries.  This
module adds what Tinderbox needs: the turn as a prompt, the decision's
schema from flint-lang, the engine as the judge of an answer, and the
closing of the tools while the model decides.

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

from tinderbox.actors.model import ModelActor, NoMessage, TurnContext
from tinderbox.actors.observing import AgUi, Observe, as_json
from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Turn, checked, template_of


@dataclass
class ClosedToolset(WrapperToolset[TurnContext]):
    """Tools that the model is shown but cannot call.  The decision's
    request includes them, because the conversation contains calls to them.
    The toolset answers a call with the ``closed`` prompt, as a
    ``ModelRetry``, and does not run the tool."""

    prompts: Prompts

    async def call_tool(self, name: str, tool_args: dict[str, Any], ctx: RunContext[TurnContext], tool: ToolsetTool[TurnContext]) -> Any:
        raise ModelRetry(self.prompts.closed(ctx.deps))


class AgentActor(ModelActor):
    """An actor that a language model drives: it works, then it decides.

    *model* is a Pydantic AI model, or the name of one.  *brief* is the
    deployment's own text to the model about its role.  *instructions*
    maps a message's name to its instruction, as the head of a protocol
    document has them.  *prompts* holds the texts that the model is shown.
    *tools* and *toolsets* are what the model reads with, in the forms that
    Pydantic AI accepts.

    *limits* bounds the work.  When the work reaches a limit, the model
    decides on what it has.  When a limit stops the model before it has
    read or said anything, the actor raises Pydantic AI's
    ``UsageLimitExceeded``.  With a request limit of 0, the model decides
    at once.  *attempts* is how many answers the model can give to the
    decision.  *settings* are sent with each request.

    *observe* is called with an event for each thing that the model is sent
    and each thing that it answers.  *events* makes those events, which are
    AG-UI's (``observing``).  *capabilities* are Pydantic AI capabilities,
    for both runs of a turn; a capability is Pydantic AI's own way to wrap a
    request to the model or a tool call.

    A subclass can override one step: ``context`` (inherited from
    ``ModelActor``), ``work``, ``decide``, ``output`` and ``accept`` each
    do one thing, and ``ran`` performs one run of a Pydantic AI agent and
    reports to the observer what the run did.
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
        """The actor's toolsets at this moment: its own tools, and the
        toolsets that it was given.  The given toolsets may be a function,
        which is called at each turn.  So a toolset that is offered or
        withdrawn after the actor was made appears, or disappears, at the
        next turn."""
        given = self._toolsets() if callable(self._toolsets) else self._toolsets
        return [*self._own, *given]

    @property
    def has_tools(self) -> bool:
        """Whether the actor has a tool now."""
        return len(self.offered()) > 0

    def context(self, turn: Turn) -> TurnContext:
        """The ``TurnContext`` of *turn*, which the prompts and the tools
        read, with the toolsets that the role is offered when the turn
        begins."""
        offered = self.offered()
        return replace(super().context(turn), tools=len(offered) > 0, toolsets=tuple(offered))

    async def __call__(self, turn: Turn) -> Transaction:
        """Return the transaction for *turn*, or raise ``NoMessage``."""
        context = self.context(checked(self.protocol, turn))
        try:
            return await self.decide(context, await self.work(context))
        except UnexpectedModelBehavior as error:
            raise NoMessage(turn["role"], str(error)) from error

    def _instructions(self, ctx: RunContext[TurnContext]) -> str:
        return self.prompts.instructions(ctx.deps)

    # -- a run, with what it did told ----------------------------------------------------

    async def ran(self, agent: Agent[TurnContext, Any], context: TurnContext, step: str, prompt: str, **given: Any) -> AgentRunResult[Any]:
        """One run of *agent* for the step *step* of the turn, with the
        result that ``agent.run`` returns.  This method iterates over the
        run node by node, as ``agent.run`` does.  It passes the observer the
        instructions that the model is given in the step, and what each node
        shows: what the model is sent, and what it answered.  The model is
        called as before, without streaming."""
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
        """Pass *events* to the observer, one by one and in order."""
        if self.observe is not None:
            for event in events:
                given = self.observe(context.turn, as_json(event))
                if inspect.isawaitable(given):
                    await given

    # -- work --------------------------------------------------------------------------

    async def work(self, context: TurnContext) -> list[ModelMessage]:
        """Run the work step, and return the conversation that it leaves.
        The conversation is empty when the limits allow no request."""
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
        """*messages* without a trailing message that a conversation cannot
        end with: a response whose tool calls were not answered, or an empty
        request.  A limit can stop a run after the model called its tools
        and before the tools ran."""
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
        """Run the decision step on *history*, and return the transaction
        that the model sends."""
        prompt = self.prompts.decide(context)
        if len(history) == 0:
            prompt = self.prompts.turn(context) + "\n\n" + prompt
        result = await self.ran(self.decider(context), context, "decide", prompt, message_history=list(history))
        return result.output

    def decider(self, context: TurnContext) -> Agent[TurnContext, Transaction]:
        """Make the agent for one decision.  The actor makes a new agent
        for each turn, because the agent's output type is the turn's
        messages."""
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
        """The output type that constrains the decision: one schema for
        each message that the role can send now, as flint-lang publishes
        it, and no other schema."""
        kinds = [
            StructuredDict(self.schemas.transaction([template])["anyOf"][0], name=offer.label)
            for offer, template in zip(context.offers, context.turn["templates"])
        ]
        return NativeOutput(kinds, name="message")

    def accept(self, ctx: RunContext[TurnContext], given: dict[str, Any]) -> Transaction:
        """Return *given* as a transaction when it is a message of the turn
        and the engine accepts it.  Otherwise raise ``ModelRetry`` with the
        ``refused`` prompt, which tells the model why, so that the model is
        asked again."""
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
