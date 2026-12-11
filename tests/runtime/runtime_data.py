"""What the tests of the runtime share: the returns desk and its actors,
a model that answers as support, and plugins that a deployment of a test
names as ``runtime_data:Name``."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import charter.verifier.verdict
from charter.ail import Charters
from charter.protocol import ProtocolDocument
from charter.engine import Engine
from charter.model.protocol import Protocol
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.decision import ChoiceAnswer, ChoiceQuestion, DecisionAnswer, DecisionModel, DecisionModelSettings, DecisionRequest, DecisionResponse, NoulAnswer
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from tinderbox.actors import TurnContext
from tinderbox.host import Actor, StateStore, Turn
from firebox import Context, Plugin, PluginConfig
from tinderbox.log import Log
from tinderbox.runtime import AgentRole, DecisionRole, DispatchFinished, ProtocolRuntime, Runtime, ToolCalling, Toolsets

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT = ROOT / "examples" / "returns-desk" / "refund.protocol.json"


def example(folder: str, name: str) -> ModuleType:
    """A module of an example, by its file."""
    spec = importlib.util.spec_from_file_location(f"runtime_example_{name}", ROOT / "examples" / folder / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DESK = example("returns-desk", "desk")
"""``examples/returns-desk/desk.py``: the protocol, a function for each
role, and how a return begins."""

# The actors of the desk, where a deployment of a test names them: ``runtime_data:carrier``.
customer: Actor = DESK.customer
support: Actor = DESK.support
carrier: Actor = DESK.carrier
payments: Actor = DESK.payments
finance: Actor = DESK.finance

ACTORS: dict[str, Actor] = {"customer": customer, "support": support, "carrier": carrier, "payments": payments, "finance": finance}


async def slow_carrier(turn: Turn) -> Any:
    """The carrier as a coroutine function."""
    await asyncio.sleep(0)
    return carrier(turn)


STUCK: list[str] = []
"""The return of each turn that ``stuck_carrier`` was asked for."""


async def stuck_carrier(turn: Turn) -> Any:
    """A carrier that never answers."""
    STUCK.append(turn["templates"][0]["keys"]["returnId"])
    await asyncio.Event().wait()


NOT_A_FUNCTION = "a text"

QUICK = 0.05
"""The ``idle`` of a runtime in a test.  A run that is stopped while it
waits for an entry leaves a thread that waits that long, and the test
waits for the thread when it ends."""


def triage_document() -> Any:
    """The protocol document of ``examples/triage``, with the verdict that
    shows it safe: a role that a decision model can act as."""
    source = (ROOT / "examples" / "triage" / "triage.charter").read_text(encoding="utf-8")
    document = ProtocolDocument.from_json(Charters().documents(source)["Triage"])
    verdict: Any = charter.verifier.verdict.verdict(document.protocol, max_states=3000)
    return document.with_verdict(verdict).to_json()


class Flaky(Exception):
    """An error that a policy of a test takes as transient."""


@contextmanager
def assigned(runtime: Runtime, actors: Mapping[str, Actor]) -> Iterator[None]:
    """*runtime* with an actor for each role of the returns desk that
    *actors* names."""
    with ExitStack() as stack:
        for role, actor in actors.items():
            stack.enter_context(runtime.assign(f"Refund/{role}", actor))
        yield


async def until(condition: Callable[[], bool], *, within: float = 5.0) -> None:
    """Wait until *condition* holds; a failure after *within* seconds."""
    async with asyncio.timeout(within):
        while not condition():
            await asyncio.sleep(0.01)


def done(protocol: Protocol, log: Log) -> list[str]:
    """The returns that are done, as the log has them."""
    engine = Engine(protocol)
    return sorted(name for name, record in DESK.whole(protocol, log).items() if engine.done(record))


def sent(log: Log) -> list[tuple[str, str, str]]:
    """Each message that a role sent, in the order of the log: the role,
    the message and the return."""
    return [
        (kept.value["role"], kept.value["message"]["message"], kept.value["message"]["keys"]["returnId"])
        for kept in log.read(0, 10_000)
        if kept.value["form"] == "host.entry/1" and kept.value["kind"] == "sent"
    ]


# -- a model at support -------------------------------------------------------------


class Support:
    """A model that answers as support of the returns desk.  While it
    works it calls each of its tools once, with no argument, and then says
    that it is done.  Asked to decide, it approves a return and refunds
    it.  It keeps the tools that each request had, what each tool
    gave, and what it was sent."""

    def __init__(self) -> None:
        self.tools: list[list[str]] = []
        self.returned: list[tuple[str, Any]] = []
        self.said: list[str] = []
        """Each text that the model was sent as the user's."""
        self.model = FunctionModel(self._answer)

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.tools.append([tool.name for tool in info.function_tools])
        self.said.extend(str(part.content) for message in messages for part in message.parts if isinstance(part, UserPromptPart))
        held = info.model_request_parameters.output_object
        if held is None:
            returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
            if len(info.function_tools) > 0 and len(returns) == 0:
                return ModelResponse(parts=[ToolCallPart(tool.name, {}, tool_call_id=f"call-{number}") for number, tool in enumerate(info.function_tools)])
            self.returned.extend((part.tool_name, part.content) for part in returns)
            return ModelResponse(parts=[TextPart("I have read what I need.")])
        dec = held.json_schema["properties"]["decision"]
        branches = dec["anyOf"] if "anyOf" in dec else [dec]
        offered = {one["properties"]["message"]["const"] for one in branches}
        message = "Approve" if "Approve" in offered else "Refund"
        # Extract returnId from the turn record in the opening user prompt if needed.
        return_id = "R-1"
        for text in self.said:
            if '"returnId": "' in text:
                return_id = text.split('"returnId": "', 1)[1].split('"', 1)[0]
                break
        out = {"decision": "approved", "label": f"DHL-RET-{return_id}"} if message == "Approve" else {"amount": "89.90"}
        return ModelResponse(parts=[TextPart(json.dumps({"decision": {"message": message, "out": out}}))])


SUPPORT = Support()
"""The model of ``ScriptedSupport``.  A test that reads it makes it anew
first: ``runtime_data.SUPPORT = Support()``."""

MADE: list[Any] = []
"""Each actor that ``ScriptedSupport`` and ``ScriptedTriage`` made."""


class ScriptedSupport(AgentRole):
    """The agent plugin, with the model of the tests in place of an
    endpoint."""

    def model(self) -> Model | str:
        return SUPPORT.model

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        MADE.append(super().actor(ctx, protocol, role))
        return MADE[-1]


class Picks(DecisionModel):
    """A decision model that picks the first option of each question, and
    says no to each yes or no."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[DecisionRequest] = []

    @property
    def model_name(self) -> str:
        return "picks"

    @property
    def system(self) -> str:
        return "test"

    @property
    def base_url(self) -> str | None:
        return None

    async def decide(self, request: DecisionRequest, model_settings: DecisionModelSettings) -> DecisionResponse:
        self.requests.append(request)
        answers: dict[str, DecisionAnswer] = {}
        for name, question in request.questions.items():
            if isinstance(question, ChoiceQuestion):
                choice = next(iter(question.criteria))
                answers[name] = ChoiceAnswer(choice=choice, confidence=0.9, probabilities={choice: 0.9})
            else:
                answers[name] = NoulAnswer(noul=0.1)
        return DecisionResponse(answers=answers, model_name="picks")


class ScriptedTriage(DecisionRole):
    """The decision plugin, with a model of the tests in place of an
    endpoint."""

    def model(self) -> DecisionModel:
        return Picks()

    def actor(self, ctx: Context, protocol: Protocol, role: str) -> Actor:
        MADE.append(super().actor(ctx, protocol, role))
        return MADE[-1]


# -- plugins of a test's deployment -------------------------------------------------


class QuickRuntime(ProtocolRuntime):
    """The runtime plugin, with the ``idle`` of the tests."""

    def runtime(self, log: Log, state: StateStore, protocols: list[Protocol]) -> Runtime:
        return Runtime(log, protocols, state=state, policy=self.policy(), idle=QUICK)


class BeginConfig(PluginConfig):
    returns: int = 1


class Begin(Plugin[BeginConfig]):
    """Begins some returns when it is mounted, as something outside the
    runtime does in a deployment."""

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        DESK.begin(runtime.host, runtime.role("Refund/customer")[0], self.config.returns)


def stock() -> str:
    """How many pairs of the shoe are in stock."""
    return "7 pairs"


class OffersConfig(PluginConfig):
    roles: list[str]


class Offers(Plugin[OffersConfig]):
    """Offers one tool to some roles."""

    needs = (Toolsets,)

    async def mount(self, ctx: Context) -> None:
        tools: FunctionToolset[TurnContext] = FunctionToolset([stock])
        await ctx.enter(ctx.get(Toolsets).offer(self.config.roles, tools))


HEARD: list[str] = []
"""The role of each ask that ``Hears`` was told of."""


class Hears(Plugin):
    """A plugin of a deployment that listens to an event of the runtime,
    through its context.  It needs nothing: an event is listened to, and
    no service is asked for."""

    async def mount(self, ctx: Context) -> None:
        ctx.on(DispatchFinished, lambda event: HEARD.append(event.result["role"]))


class OutOfStock(Plugin):
    """A plugin of a deployment that is around each tool that an agent
    calls, and answers in the place of one: it does not go on to the
    tool."""

    async def mount(self, ctx: Context) -> None:
        ctx.on(ToolCalling, lambda calling, next: "none left" if calling.tool == "stock" else next())


CLOSED: list[str] = []
"""What ``Closes`` took away, in order."""


class Closes(Plugin):
    """A plugin beside the actors whose undo a test reads: by then the
    runtime must have ended."""

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        ctx.defer(lambda: CLOSED.append("running" if runtime.dispatcher is not None else "ended"))


def broken_support(turn: Turn) -> Any:
    """An actor of support that raises an error which no policy names."""
    raise RuntimeError("the support desk is broken")
