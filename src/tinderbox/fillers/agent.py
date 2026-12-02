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

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from flint.adapters.schemas import Schemas
from flint.engine import Engine
from flint.engine.types import Transaction
from flint.model.protocol import Protocol
from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext, StructuredDict, capture_run_messages
from pydantic_ai.exceptions import ModelAPIError, ModelQuotaExceededError, ModelRequestRejectedError, UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import Tool
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, FunctionToolset, ToolsetTool, WrapperToolset
from pydantic_ai.usage import UsageLimits

from tinderbox.fillers.prompts import Prompts
from tinderbox.fillers.turns import Turn, checked, kind, template_of


@dataclass(frozen=True)
class Supply:
    """A value that a message asks its sender to supply: its name, and a
    few words on what it takes."""

    name: str
    kind: str


@dataclass(frozen=True)
class Offer:
    """A message that the role can send now, as a prompt shows it."""

    message: str
    instruction: str | None
    copy: dict[str, Any]
    """What the answer copies: the protocol, the message and its keys."""
    reads: dict[str, Any]
    supplies: list[Supply]


@dataclass(frozen=True)
class TurnContext:
    """What a prompt and a tool can read of a turn.  It is the ``deps`` of
    each run of the turn."""

    protocol: Protocol
    turn: Turn
    brief: str
    offers: list[Offer]
    tools: bool
    """Whether the role has tools."""

    def variables(self) -> dict[str, Any]:
        """What a template can name."""
        return {
            "role": self.turn["role"],
            "protocol": self.protocol.name,
            "brief": self.brief,
            "record": self.turn["record"],
            "offers": self.offers,
            "tools": self.tools,
        }


class NoMessage(Exception):
    """The model gave no message that its role can send now: its answers
    to the decision were not taken as often as the filler allows, or it did
    something else that a model must not do."""

    def __init__(self, role: str, why: str) -> None:
        self.role = role
        super().__init__(f"'{role}' gave no message that it can send: {why}")


TRANSIENT: tuple[type[Exception], ...] = (NoMessage, UsageLimitExceeded, ModelAPIError)
"""The errors of an ``AgentFiller`` after which another ask can go well:
the model gave no message, a limit stopped it before it had read anything,
or the endpoint did not answer as it should.  A model does not answer the
same twice, so the first two are transient too."""

PERMANENT: tuple[type[Exception], ...] = (ModelRequestRejectedError, ModelQuotaExceededError)
"""The errors after which another ask cannot go well until somebody
changes something: the endpoint refused the request (the key, the name of
the model, the size of the context, the schema), or a quota is spent.
They are subclasses of ``ModelAPIError``; a policy asks the permanent
classes first."""


@dataclass
class ClosedToolset(WrapperToolset[TurnContext]):
    """Tools that the model is shown and cannot call.  The decision has
    them, because the conversation has their calls; a call is answered with
    the ``closed`` prompt, and nothing runs."""

    prompts: Prompts

    async def call_tool(self, name: str, tool_args: dict[str, Any], ctx: RunContext[TurnContext], tool: ToolsetTool[TurnContext]) -> Any:
        raise ModelRetry(self.prompts.closed(ctx.deps))


class AgentFiller:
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
    go with each request.

    A subclass can change a step: ``context``, ``work``, ``decide``,
    ``output`` and ``accept`` are each one thing.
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
        toolsets: Sequence[AbstractToolset[TurnContext]] = (),
        limits: UsageLimits | None = None,
        attempts: int = 3,
        settings: ModelSettings | None = None,
    ) -> None:
        if attempts < 1:
            raise ValueError("the model answers the decision once or more")
        self.protocol = protocol
        self.model = model
        self.brief = brief.strip()
        self.instructions = dict(instructions or {})
        self.prompts = prompts if prompts is not None else Prompts()
        self.limits = limits if limits is not None else UsageLimits(request_limit=8)
        self.attempts = attempts
        self.settings = settings
        self.engine = Engine(protocol)
        self.schemas = Schemas(protocol)
        self.has_tools = len(tools) > 0 or len(toolsets) > 0
        self.toolset: AbstractToolset[TurnContext] = CombinedToolset([FunctionToolset(list(tools)), *toolsets])
        self.worker: Agent[TurnContext, str] = Agent(
            model,
            output_type=str,
            deps_type=TurnContext,
            instructions=self._instructions,
            toolsets=[self.toolset] if self.has_tools else None,
            model_settings=settings,
        )

    async def __call__(self, turn: Turn) -> Transaction:
        """The transaction of *turn*, or ``NoMessage``."""
        context = self.context(checked(self.protocol, turn))
        try:
            return await self.decide(context, await self.work(context))
        except UnexpectedModelBehavior as error:
            raise NoMessage(turn["role"], str(error)) from error

    # -- the turn as the model is shown it ---------------------------------------------

    def context(self, turn: Turn) -> TurnContext:
        """What the prompts and the tools read of *turn*."""
        offers: list[Offer] = []
        for template in turn["templates"]:
            properties = self.schemas.supply(template)["properties"]
            offers.append(
                Offer(
                    message=template["message"],
                    instruction=self.instructions.get(template["message"]),
                    copy={"protocol": template["protocol"], "message": template["message"], "keys": template["keys"]},
                    reads=dict(template["in"]),
                    supplies=[Supply(name, kind(properties[name])) for name in template["supply"]],
                )
            )
        return TurnContext(protocol=self.protocol, turn=turn, brief=self.brief, offers=offers, tools=self.has_tools)

    def _instructions(self, ctx: RunContext[TurnContext]) -> str:
        return self.prompts.instructions(ctx.deps)

    # -- work --------------------------------------------------------------------------

    async def work(self, context: TurnContext) -> list[ModelMessage]:
        """The model works.  The conversation that it leaves; empty when
        the limits give it no request."""
        if self.limits.request_limit == 0:
            return []
        with capture_run_messages() as messages:
            try:
                await self.worker.run(self.prompts.turn(context) + "\n\n" + self.prompts.work(context), deps=context, usage_limits=self.limits)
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
        result = await self.decider(context).run(prompt, message_history=list(history), deps=context)
        return result.output

    def decider(self, context: TurnContext) -> Agent[TurnContext, Transaction]:
        """The agent of one decision.  It is made for the turn, because
        its output is the turn's messages."""
        agent: Agent[TurnContext, Any] = Agent(
            self.model,
            output_type=self.output(context),
            deps_type=TurnContext,
            instructions=self._instructions,
            toolsets=[ClosedToolset(self.toolset, self.prompts)] if self.has_tools else None,
            retries=self.attempts - 1,
            model_settings=ModelSettings(**{**(self.settings or {}), "tool_choice": "none"}),
        )
        agent.output_validator(self.accept)
        return agent

    def output(self, context: TurnContext) -> NativeOutput[Any]:
        """What the decision is held to: one schema for each message that
        the role can send now, as flint-lang publishes it, and no other."""
        templates = context.turn["templates"]
        names = [template["message"] for template in templates]
        kinds = []
        for number, template in enumerate(templates, start=1):
            schema = self.schemas.transaction([template])["anyOf"][0]
            # Two templates of one message, of two rounds, need two names.
            name = template["message"] if names.count(template["message"]) == 1 else f"{template['message']}_{number}"
            kinds.append(StructuredDict(schema, name=name))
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
