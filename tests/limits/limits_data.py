"""What the tests of the plugin ``concurrency-limits`` share: the returns desk, a
runtime with a short ``idle``, and a support that works until a test lets
it go, which a deployment of a test names as ``limits_data:Name``."""

from __future__ import annotations

import asyncio
import importlib.util
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from charter.engine import Engine
from charter.model.protocol import Protocol

from firebox import Context, Plugin, PluginConfig
from tinderbox.host import StateStore, Turn
from tinderbox.log import Log
from tinderbox.runtime import ProtocolRuntime, Runtime

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT = ROOT / "examples" / "returns-desk" / "refund.protocol.json"
QUICK = 0.05
"""The ``idle`` of a runtime in a test."""


def example() -> ModuleType:
    """``examples/returns-desk/desk.py``: the protocol, a function for each role, and how a return begins."""
    spec = importlib.util.spec_from_file_location("limits_example_desk", ROOT / "examples" / "returns-desk" / "desk.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DESK = example()

customer = DESK.customer
carrier = DESK.carrier
payments = DESK.payments
finance = DESK.finance


def of(turn: Turn) -> str:
    """The return that *turn* is of."""
    name: str = turn["templates"][0]["keys"]["returnId"]
    return name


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
    """Each message that a role sent, in the order of the log: the role, the message and the return."""
    return [
        (kept.value["role"], kept.value["message"]["message"], kept.value["message"]["keys"]["returnId"])
        for kept in log.read(0, 10_000)
        if kept.value["form"] == "host.entry/1" and kept.value["kind"] == "sent"
    ]


AT_WORK: list[str] = []
"""The return of each turn that ``working_support`` was asked for and has not answered."""

GO: dict[str, asyncio.Event] = {}
"""What ``working_support`` waits for, by the return; a test sets it."""


async def working_support(turn: Turn) -> Any:
    """A support that works on a turn until the test lets that return go."""
    name = of(turn)
    AT_WORK.append(name)
    try:
        await GO.setdefault(name, asyncio.Event()).wait()
        return DESK.support(turn)
    finally:
        AT_WORK.remove(name)


class QuickRuntime(ProtocolRuntime):
    """The runtime plugin, with the ``idle`` of the tests."""

    def runtime(self, log: Log, state: StateStore, protocols: list[Protocol]) -> Runtime:
        return Runtime(log, protocols, state=state, policy=self.policy(), idle=QUICK)


class BeginConfig(PluginConfig):
    returns: int = 1


class Begin(Plugin[BeginConfig]):
    """Begins some returns when it is mounted."""

    needs = (Runtime,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        DESK.begin(runtime.host, runtime.role("Refund/customer")[0], self.config.returns)
