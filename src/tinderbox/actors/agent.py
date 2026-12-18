"""LLM-backed actor harness built on Pydantic AI.

Externally, ``AgentActor`` behaves like any other actor: it accepts a ``Turn``
and returns a filled transaction. Internally, each turn runs two Pydantic AI
agent stages:

1. **Work:** The model inspects context with its tools and reasons freely.
   This stage ends when the model responds without a tool call or hits the
   configured usage limits.
2. **Decide:** A second run over the accumulated conversation history. Tools
   remain listed in the request so existing tool-call history stays valid,
   but they are closed via ``ClosedToolset``. Output is constrained to the
   JSON Schema of the messages the role can currently send, so every valid
   completion produces a message.

Pydantic AI handles the agent loop, tool dispatch, model calls, and retries.
This module supplies Tinderbox-specific pieces: turn prompts, charter
decision schemas, engine-backed output validation, and tool closure during
the decision stage.

Tools are expected to be read-only. The harness cannot enforce this at
runtime: a mutating tool violates the rule that all state changes go through
the log, and is the responsibility of the caller that provides it.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

from charter.engine.types import Transaction
from charter.model.protocol import Protocol
from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext, StructuredDict, ToolOutput, capture_run_messages
from pydantic_ai.capabilities import AbstractCapability
from ag_ui.core import BaseEvent
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.run import AgentRunResult
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import Tool, ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, FunctionToolset, ToolsetTool, WrapperToolset
from pydantic_ai.toolsets.external import TOOL_SCHEMA_VALIDATOR
from pydantic_ai.usage import UsageLimits

from tinderbox.actors.memory import (
    Compactor,
    MemoryMode,
    MemoryStore,
    can_continue_enactment,
    enactment_keys,
    expects_reply,
    trim_history_window,
)
from tinderbox.actors.model import ModelActor, NoMessageError, Offer, TurnContext
from tinderbox.actors.observing import AgUi, Observe, as_json
from tinderbox.actors.prompts import Prompts
from tinderbox.actors.turns import Template, Turn, template_of, turn_values, validate_turn

_YIELDED_TX: ContextVar[list[Transaction] | None] = ContextVar("_tinderbox_yielded_tx", default=None)

RESUME_ENACTMENT_PROMPT = (
    "Your enactment turn has resumed with the updated enactment record above. "
    "Continue from your restored working state, incorporate any new information in the record, and complete your turn."
)

RESUME_ELEPHANT_PROMPT = (
    "A new protocol turn has arrived (shown above). "
    "Your prior working memory from earlier turns/enactments is preserved above; "
    "use it to avoid redundant re-orientation while grounding any new decisions in the current turn record."
)


@dataclass
class ClosedToolset(WrapperToolset[TurnContext]):
    """Wrapper toolset that exposes tool schemas to the model without allowing calls.

    Used during the decision stage so prior tool calls in the conversation
    history remain schema-valid. Any tool invocation raises ``ModelRetry``
    with the rendered ``closed`` prompt instead of executing the tool.

    Attributes:
        prompts: Prompt renderer used to generate the refusal message.
    """

    prompts: Prompts

    async def call_tool(self, name: str, tool_args: dict[str, Any], ctx: RunContext[TurnContext], tool: ToolsetTool[TurnContext]) -> Any:
        raise ModelRetry(self.prompts.closed(ctx.deps))


class _HistoricalClosedToolset(AbstractToolset[TurnContext]):
    """Read-only stub toolset exposing previously called tool names (e.g. yielded
    message tools from earlier rounds) as closed tools so provider tool-call
    histories remain schema-valid during ``decide`` or later turns."""

    def __init__(self, names: Sequence[str], prompts: Prompts, *, max_retries: int = 3) -> None:
        self._names = tuple(dict.fromkeys(names))
        self._prompts = prompts
        self._max_retries = max(1, max_retries)

    @property
    def id(self) -> str | None:
        return "tinderbox-historical-closed"

    async def get_tools(self, ctx: RunContext[TurnContext]) -> dict[str, ToolsetTool[TurnContext]]:
        return {
            name: ToolsetTool(
                toolset=self,
                tool_def=ToolDefinition(
                    name=name,
                    description="Closed protocol message tool from an earlier step.",
                    parameters_json_schema={"type": "object", "properties": {}, "additionalProperties": True},
                ),
                max_retries=self._max_retries,
                args_validator=TOOL_SCHEMA_VALIDATOR,
            )
            for name in self._names
        }

    async def call_tool(self, name: str, tool_args: dict[str, Any], ctx: RunContext[TurnContext], tool: ToolsetTool[TurnContext]) -> Any:
        raise ModelRetry(self._prompts.closed(ctx.deps))


def _historical_tool_names(history: Sequence[ModelMessage]) -> list[str]:
    """Return distinct tool names referenced in ``ToolCallPart``s of *history*."""
    seen: list[str] = []
    for msg in history:
        if isinstance(msg, ModelResponse):
            for part in msg.parts:
                if isinstance(part, ToolCallPart) and part.tool_name not in seen:
                    seen.append(part.tool_name)
    return seen


class AgentActor(ModelActor):
    """LLM-backed actor that runs a read/reason work stage followed by a constrained decision stage.

    Args:
        protocol: Charter protocol definition for the enactment.
        model: Pydantic AI ``Model`` instance or model identifier string.
        brief: Deployment-specific description of the role shown to the model.
        instructions: Optional mapping of message names (or ``Message.value`` /
            value names) to instructions, as declared in a protocol document header.
        prompts: ``Prompts`` instance supplying the Jinja templates shown to the model.
        tools: Read-only tools accepted by Pydantic AI (``Tool`` instances or callables).
        toolsets: Static sequence of toolsets or a zero-argument callable returning
            toolsets at the start of each turn.
        limits: ``UsageLimits`` bounding the work stage (defaults to
            ``UsageLimits(request_limit=8)``). If the work stage hits a limit
            after at least one model response, the actor proceeds to decide on
            what it gathered; if stopped before the model produces anything,
            ``UsageLimitExceeded`` propagates. If ``request_limit == 0``, the
            model skips work and decides immediately.
        attempts: Maximum decision attempts allowed (must be >= 1).
        settings: Optional ``ModelSettings`` sent with every model request.
        observe: Optional callback receiving each AG-UI event emitted during the turn.
        events: ``AgUi`` event builder used to translate Pydantic AI messages into
            AG-UI events.
        capabilities: Pydantic AI capabilities applied to both runs of a turn to
            wrap model requests or tool calls.

    Raises:
        ValueError: If ``attempts < 1``.

    Subclass hooks:
        Override individual steps via ``context`` (inherited from ``ModelActor``),
        ``work``, ``decide``, ``build_output_spec``, ``validate_decision``, or
        ``run_step`` (runs a single Pydantic AI agent and forwards its events to
        ``observe``).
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
        harness: Mapping[str, Any] | Callable[[], Mapping[str, Any]] | None = None,
        memory: MemoryMode = "goldfish",
        memory_store: MemoryStore | None = None,
        session_field: str | None = None,
        max_history_messages: int | None = None,
        compactor: Compactor | None = None,
        message_tools: Sequence[str] = (),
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
        self._harness = harness
        self.memory: MemoryMode = memory
        self._memory_store: MemoryStore | None = memory_store if memory_store is not None else (MemoryStore() if memory != "goldfish" else None)
        self.session_field = session_field
        self.max_history_messages = max_history_messages
        self.compactor = compactor
        self.message_tools: tuple[str, ...] = tuple(message_tools)
        self._own: list[AbstractToolset[TurnContext]] = [FunctionToolset(list(tools))] if len(tools) > 0 else []
        self._toolsets = toolsets
        # Toolsets are supplied per run rather than bound to the shared worker agent.
        self.worker: Agent[TurnContext, str] = Agent(
            model,
            output_type=str,
            deps_type=TurnContext,
            instructions=self._instructions,
            model_settings=settings,
        )

    def resolve_toolsets(self) -> list[AbstractToolset[TurnContext]]:
        """Return the toolsets currently available to this actor.

        Combines the actor's own ``tools`` with ``toolsets``. If ``toolsets``
        is a callable, it is invoked on each call so toolsets offered or
        withdrawn after construction take effect on the next turn.
        """
        given = self._toolsets() if callable(self._toolsets) else self._toolsets
        return [*self._own, *given]

    @property
    def has_tools(self) -> bool:
        """Whether the actor currently has any tools available."""
        return len(self.resolve_toolsets()) > 0

    def context(self, turn: Turn) -> TurnContext:
        """Build the ``TurnContext`` for ``turn`` with the currently offered toolsets."""
        toolsets = self.resolve_toolsets()
        base = super().context(turn)
        has_msg_tools = bool(self._allowed_message_tools(base))
        return replace(base, tools=len(toolsets) > 0 or has_msg_tools, toolsets=tuple(toolsets))

    def _allowed_message_tools(self, context: TurnContext) -> list[tuple[Offer, Template]]:
        """Return ``(offer, template)`` pairs explicitly allowed to be emitted as mid-work tools."""
        if not self.message_tools:
            return []
        allow_all = "*" in self.message_tools
        allowed = set(self.message_tools)
        matched: list[tuple[Offer, Template]] = []
        for offer, template in zip(context.offers, context.turn["templates"]):
            if allow_all or template["message"] in allowed or offer.label in allowed:
                matched.append((offer, template))
        return matched

    @staticmethod
    def message_tool_name(label: str) -> str:
        """Canonical mid-work tool name for an allowed Charter message offer."""
        return f"send_{label}"

    def _build_work_agent(self, context: TurnContext) -> tuple[Agent[TurnContext, Any], set[str]]:
        """Return the Pydantic AI agent for ``work`` and the set of active message tool names.

        When no ``message_tools`` match the turn's enabled offers, returns ``(self.worker, set())``
        with zero overhead. Otherwise returns a per-turn agent exposing each allowed Charter
        message as a ``sequential=True`` ``ToolOutput`` alongside ``str`` (so plain-text
        completion falls through to Phase 2 ``decide`` cleanly).
        """
        allowed = self._allowed_message_tools(context)
        if not allowed:
            return self.worker, set()
        tool_outputs: list[ToolOutput[Any]] = []
        by_tool_name: dict[str, Offer] = {}
        for offer, template in allowed:
            tname = self.message_tool_name(offer.label)
            by_tool_name[tname] = offer
            schema = dict(self.schemas.supply(template))
            props = {k: dict(v) for k, v in (schema.get("properties") or {}).items()}
            for param, pschema in props.items():
                desc = self.instructions.get(f"{template['message']}.{param}") or self.instructions.get(param)
                if desc and "description" not in pschema:
                    pschema["description"] = desc
            schema["properties"] = props
            msg_desc = self.instructions.get(template["message"]) or f"Emit protocol message '{template['message']}' and yield the turn."
            tool_outputs.append(
                ToolOutput(
                    StructuredDict(schema, name=offer.label),
                    name=tname,
                    description=msg_desc,
                    sequential=True,
                )
            )

        agent: Agent[TurnContext, Any] = Agent(
            self.model,
            output_type=[*tool_outputs, str],
            deps_type=TurnContext,
            instructions=self._instructions,
            retries=self.attempts - 1,
            model_settings=self.settings,
        )

        @agent.output_validator
        def _validate_message_tool(ctx: RunContext[TurnContext], output: Any) -> Any:
            if isinstance(output, str):
                return output
            tool_name = ctx.tool_name
            if not tool_name or tool_name not in by_tool_name:
                raise ModelRetry(self.prompts.refused(ctx.deps, f"unexpected message tool {tool_name!r}"))
            offer = by_tool_name[tool_name]
            return self.validate_decision(ctx, {"decision": {"message": offer.label, "out": output}})

        return agent, set(by_tool_name)

    def _memory_key(self, turn: Turn) -> str | None:
        if self.memory == "goldfish":
            return None
        role = turn["role"]
        if self.memory == "enactment":
            record = turn.get("record")
            if isinstance(record, Mapping):
                ekeys = enactment_keys(self.protocol, record)
                if ekeys is not None:
                    return MemoryStore.enactment_key(self.protocol.content_hash, role, ekeys)
                return None
            templates = turn.get("templates") or []
            if not templates:
                return None
            keys = templates[0].get("keys")
            if not isinstance(keys, Mapping):
                return None
            return MemoryStore.enactment_key(self.protocol.content_hash, role, keys)
        # elephant: cross-enactment memory keyed by optional session_field (or "default").
        session_id = "default"
        if self.session_field:
            vals = turn_values(turn)
            raw = vals.get(self.session_field)
            if raw is not None and str(raw).strip():
                session_id = str(raw).strip()
        return MemoryStore.session_key(self.protocol.content_hash, role, session_id)

    async def __call__(self, turn: Turn) -> Transaction:
        """Execute ``turn`` and return the accepted ``Transaction``.

        Raises:
            NoMessageError: If the model fails to produce an accepted message or
                triggers ``UnexpectedModelBehavior``.
            UsageLimitExceeded: If the work stage hits a usage limit before
                producing any model response.
        """
        validated = validate_turn(self.protocol, turn)
        mkey = self._memory_key(validated)
        prior: list[ModelMessage] = (
            self._memory_store.load(mkey)
            if (self.memory != "goldfish" and self._memory_store is not None and mkey is not None)
            else []
        )
        if prior and self.max_history_messages is not None:
            prior = trim_history_window(prior, self.max_history_messages)
        context = replace(self.context(validated), resumed=bool(prior), restored_messages=len(prior))
        if self._harness is not None:
            metadata = self._harness() if callable(self._harness) else self._harness
            await self.notify_observer(context, self.events.harness_event(metadata))
        yielded_box: list[Transaction] = []
        token = _YIELDED_TX.set(yielded_box)
        try:
            history = await self.work_with_history(context, prior) if prior else await self.work(context)
            tx = yielded_box[-1] if yielded_box else await self.decide(context, history)
        except UnexpectedModelBehavior as error:
            raise NoMessageError(turn["role"], str(error)) from error
        finally:
            _YIELDED_TX.reset(token)
        if self.memory != "goldfish" and self._memory_store is not None:
            await self._persist_memory(mkey, context, history, tx)
        return tx

    async def _persist_memory(
        self,
        key: str | None,
        context: TurnContext,
        history: Sequence[ModelMessage],
        tx: Transaction,
    ) -> None:
        assert self._memory_store is not None
        if self.memory == "enactment":
            role = context.turn["role"]
            record = context.turn["record"]
            outcome = self.engine.decide(record, tx)
            if outcome["outcome"] == "accepted":
                next_record = self.engine.apply(record, outcome)
                ekeys = enactment_keys(self.protocol, next_record)
                save_key = MemoryStore.enactment_key(self.protocol.content_hash, role, ekeys) if ekeys is not None else key
                keep = can_continue_enactment(self.protocol, role, next_record, engine=self.engine)
            else:
                save_key = key
                sent_name = tx.get("message") if isinstance(tx, Mapping) else None
                keep = isinstance(sent_name, str) and expects_reply(self.protocol, role, sent_name)
            if save_key is None:
                return
            if keep and history:
                kept = await self._compact_history(history, context)
                self._memory_store.save(save_key, kept)
            else:
                self._memory_store.clear(save_key)
            return
        # elephant: always persist (after optional compactor + sliding window).
        if key is not None and history:
            kept = await self._compact_history(history, context)
            self._memory_store.save(key, kept)

    async def _compact_history(self, history: Sequence[ModelMessage], context: TurnContext) -> list[ModelMessage]:
        kept = list(history)
        if self.compactor is not None:
            compacted = self.compactor(kept, context)
            if inspect.isawaitable(compacted):
                compacted = await compacted
            kept = list(compacted)
        if self.max_history_messages is not None:
            kept = trim_history_window(kept, self.max_history_messages)
        return self.trim_incomplete_messages(kept)

    async def work_with_history(self, context: TurnContext, prior_history: Sequence[ModelMessage]) -> list[ModelMessage]:
        """Run the work stage continuing from ``prior_history`` (``enactment`` or ``elephant`` mode)."""
        if not prior_history:
            return await self.work(context)
        if self.limits.request_limit == 0:
            return list(prior_history)
        cue = RESUME_ENACTMENT_PROMPT if self.memory == "enactment" else RESUME_ELEPHANT_PROMPT
        resume_prompt = self.prompts.turn(context) + "\n\n" + cue
        work_agent, active_msg_tools = self._build_work_agent(context)
        extra_closed = [
            name for name in _historical_tool_names(prior_history) if name.startswith("send_") and name not in active_msg_tools
        ]
        run_toolsets: list[AbstractToolset[TurnContext]] = list(context.toolsets)
        if extra_closed:
            run_toolsets.append(_HistoricalClosedToolset(extra_closed, self.prompts, max_retries=max(self.attempts, 3)))
        with capture_run_messages() as messages:
            try:
                res = await self.run_step(
                    work_agent,
                    context,
                    "work",
                    resume_prompt,
                    message_history=list(prior_history),
                    usage_limits=self.limits,
                    toolsets=run_toolsets or None,
                )
                if isinstance(res.output, dict) and "protocol" in res.output and "message" in res.output:
                    box = _YIELDED_TX.get()
                    if box is not None:
                        box.append(res.output)
            except UsageLimitExceeded:
                trimmed = self.trim_incomplete_messages(messages)
                new_part = trimmed[len(prior_history) :]
                if not any(isinstance(message, ModelResponse) for message in new_part):
                    raise
                return trimmed
        return self.trim_incomplete_messages(messages)

    def _instructions(self, ctx: RunContext[TurnContext]) -> str:
        return self.prompts.instructions(ctx.deps)

    # -- agent execution and event observation -----------------------------------------

    async def run_step(self, agent: Agent[TurnContext, Any], context: TurnContext, step: str, prompt: str, **given: Any) -> AgentRunResult[Any]:
        """Execute one Pydantic AI agent run for ``step`` and emit observer events.

        Iterates over the run node by node (without streaming) using
        ``agent.iter``, reporting step start/finish, system instructions,
        model requests, and model responses to ``observe``.

        Returns:
            The ``AgentRunResult`` produced by the completed run.

        Raises:
            UnexpectedModelBehavior: If the run finishes without a result.
        """
        await self.notify_observer(context, self.events.step_started(step, self.prompts.instructions(context)))
        step_usage: dict[str, int] | None = None
        try:
            async with agent.iter(prompt, deps=context, capabilities=self.capabilities or None, **given) as run:
                try:
                    async for node in run:
                        if Agent.is_model_request_node(node):
                            await self.notify_observer(context, self.events.request_events(node.request))
                        elif Agent.is_call_tools_node(node):
                            await self.notify_observer(context, self.events.response_events(node.model_response))
                finally:
                    used = run.usage
                    step_usage = {
                        "input_tokens": used.input_tokens,
                        "output_tokens": used.output_tokens,
                        "cache_read_tokens": used.cache_read_tokens,
                        "cache_write_tokens": used.cache_write_tokens,
                        "requests": used.requests,
                        "tool_calls": used.tool_calls,
                    }
            if run.result is None:
                raise UnexpectedModelBehavior("the run ended with no result")
            return run.result
        finally:
            if step_usage is not None:
                await self.notify_observer(context, self.events.usage_event(step, step_usage))
            await self.notify_observer(context, self.events.step_finished(step))

    async def notify_observer(self, context: TurnContext, events: Sequence[BaseEvent]) -> None:
        """Forward ``events`` to ``observe`` in order, awaiting async callbacks."""
        if self.observe is not None:
            for event in events:
                given = self.observe(context.turn, as_json(event))
                if inspect.isawaitable(given):
                    await given

    # -- work stage --------------------------------------------------------------------

    async def work(self, context: TurnContext) -> list[ModelMessage]:
        """Run the work stage and return the resulting trimmed message history.

        Returns an empty list immediately if ``limits.request_limit == 0``.
        If an explicitly allowed message tool yields a valid Charter transaction,
        stores it on ``self._yielded_transaction`` so ``__call__`` skips the
        redundant ``decide`` stage.
        If ``UsageLimitExceeded`` occurs after at least one complete
        ``ModelResponse``, returns the history gathered so far; otherwise
        re-raises the exception.
        """
        if self.limits.request_limit == 0:
            return []
        work_agent, _ = self._build_work_agent(context)
        with capture_run_messages() as messages:
            try:
                res = await self.run_step(
                    work_agent,
                    context,
                    "work",
                    self.prompts.turn(context) + "\n\n" + self.prompts.work(context),
                    usage_limits=self.limits,
                    toolsets=list(context.toolsets) or None,
                )
                if isinstance(res.output, dict) and "protocol" in res.output and "message" in res.output:
                    box = _YIELDED_TX.get()
                    if box is not None:
                        box.append(res.output)
            except UsageLimitExceeded:
                # Decide using whatever history was gathered; if the limit tripped before any
                # model response, re-raise so the dispatcher treats the turn as failed.
                if not any(isinstance(message, ModelResponse) for message in self.trim_incomplete_messages(messages)):
                    raise
        return self.trim_incomplete_messages(messages)

    @staticmethod
    def trim_incomplete_messages(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
        """Trim trailing incomplete messages from ``messages``.

        Drops any trailing ``ModelResponse`` containing unanswered tool calls
        or any trailing empty ``ModelRequest``, which can occur if a usage
        limit interrupts a run between tool-call emission and tool execution.
        """
        kept = list(messages)
        while len(kept) > 0:
            last = kept[-1]
            unanswered = isinstance(last, ModelResponse) and any(isinstance(part, ToolCallPart) for part in last.parts)
            if unanswered or (isinstance(last, ModelRequest) and len(last.parts) == 0):
                kept.pop()
            else:
                break
        return kept

    # -- decision stage ----------------------------------------------------------------

    async def decide(self, context: TurnContext, history: Sequence[ModelMessage]) -> Transaction:
        """Run the constrained decision stage on ``history`` and return the chosen ``Transaction``."""
        prompt = self.prompts.decide(context)
        if len(history) == 0:
            prompt = self.prompts.turn(context) + "\n\n" + prompt
        result = await self.run_step(self.build_decision_agent(context, history), context, "decide", prompt, message_history=list(history))
        return result.output

    def build_decision_agent(self, context: TurnContext, history: Sequence[ModelMessage] = ()) -> Agent[TurnContext, Transaction]:
        """Construct a per-turn decision agent whose output schema matches ``context``."""
        closed_sets: list[AbstractToolset[TurnContext]] = []
        if context.toolsets:
            closed_sets.append(ClosedToolset(CombinedToolset(list(context.toolsets)), self.prompts))
        hist_msg_tools = [name for name in _historical_tool_names(history) if name.startswith("send_")]
        if hist_msg_tools:
            closed_sets.append(_HistoricalClosedToolset(hist_msg_tools, self.prompts, max_retries=max(self.attempts, 3)))
        agent: Agent[TurnContext, Any] = Agent(
            self.model,
            output_type=self.build_output_spec(context),
            deps_type=TurnContext,
            instructions=self._instructions,
            toolsets=closed_sets or None,
            retries=self.attempts - 1,
            model_settings=ModelSettings(**{**(self.settings or {}), "tool_choice": "none"}),
        )
        agent.output_validator(self.validate_decision)
        return agent

    def build_output_spec(self, context: TurnContext) -> NativeOutput[Any]:
        """Build a single strict-compatible ``StructuredDict`` over ``offer.label`` + ``self.schemas.supply(template)``.

        Avoids Pydantic AI's multi-output list wrapper (``{"result": {"kind": ..., "data": ...}}``)
        and lets the harness stamp fixed ``protocol`` and ``keys`` headers deterministically in
        ``validate_decision``.
        """
        branches = [
            {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "const": offer.label},
                    "out": self.schemas.supply(template),
                },
                "required": ["message", "out"],
                "additionalProperties": False,
            }
            for offer, template in zip(context.offers, context.turn["templates"])
        ]
        decision_schema: dict[str, Any] = branches[0] if len(branches) == 1 else {"anyOf": branches}
        root_schema: dict[str, Any] = {
            "type": "object",
            "properties": {"decision": decision_schema},
            "required": ["decision"],
            "additionalProperties": False,
        }
        return NativeOutput(StructuredDict(root_schema, name="decision"), name="decision")

    def validate_decision(self, ctx: RunContext[TurnContext], payload: dict[str, Any]) -> Transaction:
        """Assemble and validate the Charter ``Transaction`` against the turn's templates and engine.

        Accepts the supply-only envelope ``{"decision": {"message": "<offer.label>", "out": {...}}}``
        (stamping ``offer.copy`` deterministically) as well as legacy full transactions
        ``{"protocol", "message", "keys", "out"}``.

        Raises:
            ModelRetry: With the rendered ``refused`` prompt if the payload
                shape, protocol hash, message/keys, or engine check fails.
        """
        context = ctx.deps
        turn = context.turn
        transaction: dict[str, Any]
        if isinstance(payload, dict) and set(payload) == {"protocol", "message", "keys", "out"}:
            if payload["protocol"] != self.protocol.content_hash or template_of(turn, payload["message"], payload["keys"]) is None:
                said = f"no message that you can send now is {_format_content(payload['message'])} with the keys {_format_content(payload['keys'])}"
                raise ModelRetry(self.prompts.refused(context, said))
            transaction = payload
        else:
            inner = payload.get("decision") if isinstance(payload, dict) else None
            if not isinstance(inner, dict) or set(inner) != {"message", "out"}:
                raise ModelRetry(
                    self.prompts.refused(
                        context,
                        'expected {"decision": {"message": "<offer>", "out": {...}}} with no extra fields',
                    )
                )
            label = inner.get("message")
            by_label = {offer.label: offer for offer in context.offers}
            offer = by_label.get(label) if isinstance(label, str) else None
            if offer is None:
                valid = ", ".join(by_label)
                raise ModelRetry(self.prompts.refused(context, f"unknown message {label!r}; choose one of: {valid}"))
            out_values = inner.get("out")
            if not isinstance(out_values, dict):
                raise ModelRetry(self.prompts.refused(context, '"out" must be a JSON object'))
            transaction = {
                "protocol": offer.copy["protocol"],
                "message": offer.copy["message"],
                "keys": dict(offer.copy["keys"]),
                "out": out_values,
            }
        outcome = self.engine.decide(turn["record"], transaction)
        if outcome["outcome"] != "accepted":
            raise ModelRetry(self.prompts.refused(context, "the engine does not accept it: " + _format_content(outcome)))
        return transaction  # type: ignore[return-value]  # Validated as a Transaction by the engine.


def _format_content(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
