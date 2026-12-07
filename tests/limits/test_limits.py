"""The plugin ``concurrency-limits`` (``docs/limits.md``, LIMIT-1 to LIMIT-4).

``Limits`` is tried as a listener of a runtime's ``Dispatching``, over a log in
a file and the returns desk; the plugin, in a deployment under the kernel.
No test reaches a model.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import limits_data
import pytest
from charter.model.protocol import Protocol
from limits_data import DESK, DOCUMENT, QUICK, done, of, sent, until

from firebox import BadEntry, Entry, Kernel, Next, NotActive, plugins
from tinderbox.host import Actor, RetryPolicy, Turn
from tinderbox.limits import Limits, Slots
from tinderbox.log import Log, SqliteLog
from tinderbox.runtime import Dispatching, Runtime

ROLES = ("customer", "support", "carrier", "payments", "finance")


class Down(Exception):
    """An error after which another ask can go well."""


class Refused(Exception):
    """An error after which another ask cannot go well."""


POLICY = RetryPolicy(transient=(Down,), permanent=(Refused,), attempts=3, delay=0.01)


@pytest.fixture(scope="module")
def refund() -> Protocol:
    return DESK.protocol()


@asynccontextmanager
async def running(runtime: Runtime, support: Actor) -> AsyncIterator[asyncio.Task[None]]:
    """*runtime*, with the desk's functions as actors and *support* at support, running until the block is left."""
    with ExitStack() as stack:
        for role in ROLES:
            stack.enter_context(runtime.assign(f"Refund/{role}", support if role == "support" else getattr(DESK, role)))
        task = asyncio.create_task(runtime.run())
        try:
            yield task
        finally:
            runtime.stop()
            async with asyncio.timeout(5):
                await asyncio.wait({task})


class Counted:
    """A listener of ``Dispatching`` that counts the actors at work: put on after the limits, it is inside them."""

    def __init__(self) -> None:
        self.now: list[str] = []
        self.most = 0
        self.most_of: dict[str, int] = {}

    async def around(self, dispatching: Dispatching, next: Next) -> Any:
        self.now.append(dispatching.role)
        self.most = max(self.most, len(self.now))
        self.most_of[dispatching.role] = max(self.most_of.get(dispatching.role, 0), self.now.count(dispatching.role))
        try:
            return await next()
        finally:
            self.now.remove(dispatching.role)


async def test_limit_1_the_actors_of_a_role_that_work_at_the_same_time_never_exceed_its_number(tmp_path: Path, refund: Protocol) -> None:
    failed: set[str] = set()

    async def support(turn: Turn) -> Any:
        name = of(turn)
        await asyncio.sleep(0.01)
        if name in ("R-1", "R-4") and name not in failed:
            failed.add(name)
            # The first return fails once and is asked again; the fourth is parked, and an operator releases it.
            raise Down("once") if name == "R-1" else Refused("until it is released")
        return DESK.support(turn)

    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        runtime = Runtime(log, [refund], idle=QUICK, policy=POLICY)
        limits, counted = Limits(roles={"Refund/support": 2}), Counted()
        runtime.events.on(Dispatching, limits.wrap)
        runtime.events.on(Dispatching, counted.around)
        DESK.begin(runtime.host, refund, 8)
        async with running(runtime, support):
            await until(lambda: len(runtime.parked()) == 1)
            assert runtime.release("Refund/support", {"returnId": "R-4"})
            await until(lambda: len(done(refund, log)) == 8)
        # Two at support at the most, also with the ask that came again and the one that was released.  The limit was reached.
        assert counted.most_of["Refund/support"] == 2 and failed == {"R-1", "R-4"}
        # Each slot was given back.
        slots = limits.roles["Refund/support"]
        assert (slots.in_use, slots.waiting()) == (0, 0)

        # With a number for all roles together, no more actors than that work at the same time, whatever their roles.
        with SqliteLog.create(tmp_path / "all.sqlite") as other:
            together = Runtime(other, [refund], idle=QUICK, policy=POLICY)
            both, at_work = Limits(max_concurrent=3, roles={"Refund/support": 2}), Counted()
            together.events.on(Dispatching, both.wrap)
            together.events.on(Dispatching, at_work.around)
            DESK.begin(together.host, refund, 8)

            async def slowly(turn: Turn) -> Any:
                await asyncio.sleep(0.01)
                return DESK.support(turn)

            async with running(together, slowly):
                await until(lambda: len(done(refund, other)) == 8)
            assert at_work.most <= 3 and at_work.most_of["Refund/support"] == 2
            assert both.global_slots is not None and (both.global_slots.in_use, both.global_slots.waiting()) == (0, 0)


async def test_limit_2_asks_that_wait_begin_in_the_order_in_which_they_came_and_a_role_at_its_limit_holds_no_other_role(tmp_path: Path, refund: Protocol) -> None:
    began: list[str] = []
    go: dict[str, asyncio.Event] = {f"R-{number}": asyncio.Event() for number in range(1, 5)}

    async def support(turn: Turn) -> Any:
        name = of(turn)
        if any(template["message"] == "Approve" for template in turn["templates"]):
            began.append(name)
            await go[name].wait()
        return DESK.support(turn)

    with SqliteLog.create(tmp_path / "log.sqlite") as log:
        runtime = Runtime(log, [refund], idle=QUICK, policy=POLICY)
        # One at support, and two for all roles together.
        limits = Limits(max_concurrent=2, roles={"Refund/support": 1})
        runtime.events.on(Dispatching, limits.wrap)
        DESK.begin(runtime.host, refund, 4)
        async with running(runtime, support):
            await until(lambda: began == ["R-1"] and len(runtime.active_dispatches()) == 4)
            # Three asks wait for support's slot.  They hold no slot of the deployment.
            assert [ask["begun"] for ask in runtime.active_dispatches()] == [True, False, False, False]
            assert limits.roles["Refund/support"].waiting() == 3 and limits.global_slots is not None and limits.global_slots.in_use == 1
            go["R-1"].set()
            await until(lambda: began == ["R-1", "R-2"])
            # Support is at its limit with the second return.  The customer and the carrier of the first are asked
            # all the same: a role at its limit holds no ask of another role.
            await until(lambda: [(role, message) for role, message, name in sent(log) if name == "R-1"][-2:] == [("customer", "Ship"), ("carrier", "Received")])
            assert began == ["R-1", "R-2"]
            # Those that wait begin in the order in which they came: the third return, the fourth, and then the refund of the first.
            go["R-2"].set()
            await until(lambda: began == ["R-1", "R-2", "R-3"])
            go["R-3"].set()
            await until(lambda: began == ["R-1", "R-2", "R-3", "R-4"])
            assert ("support", "Refund", "R-1") not in sent(log)
            go["R-4"].set()
            await until(lambda: len(done(refund, log)) == 4)

    # The slots by themselves: a wait that is cancelled gives its place up, and the next in line has the slot.
    slots = Slots(1)
    await slots.acquire()
    first, second = asyncio.create_task(slots.acquire()), asyncio.create_task(slots.acquire())
    await asyncio.sleep(0)
    assert (slots.in_use, slots.waiting()) == (1, 2)
    first.cancel()
    await asyncio.wait({first})
    slots.release()
    await asyncio.wait_for(second, 1)
    assert (slots.in_use, slots.waiting()) == (1, 0)
    slots.release()
    assert slots.in_use == 0
    with pytest.raises(ValueError, match="a limit is 1 or more"):
        Slots(0)


def desk(*more: Entry) -> list[Entry]:
    """A deployment of the returns desk with a support that works until it is let go, and *more*."""
    function = {"support": "working_support"}
    return [
        Entry(id="log", name="sqlite-log", config={"file": "desk.sqlite"}),
        Entry(id="state", name="memory-state"),
        Entry(id="runtime", name="limits_data:QuickRuntime", config={"protocols": [str(DOCUMENT)]}),
        *(Entry(id=role, name="function", config={"role": f"Refund/{role}", "function": f"limits_data:{function.get(role, role)}"}) for role in ROLES),
        Entry(id="begin", name="limits_data:Begin", config={"returns": 3}),
        *more,
    ]


async def test_limit_3_when_the_plugin_is_unmounted_the_asks_that_it_held_go_on(tmp_path: Path) -> None:
    limits_data.AT_WORK.clear()
    limits_data.GO.clear()
    limits = Entry(id="limits", name="concurrency-limits", config={"roles": {"Refund/support": 1}})
    async with Kernel(plugins(desk(limits)), root=tmp_path) as kernel:
        runtime, log = kernel.get(Runtime), kernel.get(Log)
        await until(lambda: len(runtime.active_dispatches()) == 3)
        await asyncio.sleep(0.05)
        # One at support, by the limit: two asks are held.
        assert limits_data.AT_WORK == ["R-1"] and [ask["begun"] for ask in runtime.active_dispatches()] == [True, False, False]
        # The plugin goes while the deployment runs.  The asks that it held go on, and nothing limits support from then on.
        await kernel.remove("limits")
        await until(lambda: limits_data.AT_WORK == ["R-1", "R-2", "R-3"])
        assert all(ask["begun"] for ask in runtime.active_dispatches())
        for name in ("R-1", "R-2", "R-3"):
            limits_data.GO[name].set()
        await until(lambda: done(runtime.role("Refund/support")[0], log) == ["R-1", "R-2", "R-3"])


async def test_limit_4_the_settings_are_checked_when_the_plugin_is_mounted(tmp_path: Path) -> None:
    limits_data.AT_WORK.clear()
    limits_data.GO.clear()

    def root(name: str) -> Path:
        (tmp_path / name).mkdir()
        return tmp_path / name

    # A limit is 1 or more: the entry is refused before anything is mounted.
    for name, config in (("max_concurrent", {"max_concurrent": 0}), ("role", {"roles": {"Refund/support": 0}})):
        with pytest.raises(BadEntry, match="greater than or equal to 1|a limit is 1 or more"):
            plugins(desk(Entry(id="limits", name="concurrency-limits", config=config)))
    # A role that the runtime does not have is refused when the plugin is mounted.
    with pytest.raises(NotActive, match="limits"):
        await Kernel(plugins(desk(Entry(id="limits", name="concurrency-limits", config={"roles": {"Refund/nobody": 1}}))), root=root("nobody")).start(strict=True)
    assert limits_data.AT_WORK == []
    # With no settings there is no limit: every ask goes on.
    async with Kernel(plugins(desk(Entry(id="limits", name="concurrency-limits"))), root=root("none")) as kernel:
        await until(lambda: limits_data.AT_WORK == ["R-1", "R-2", "R-3"])
        assert all(ask["begun"] for ask in kernel.get(Runtime).active_dispatches())
        for name in ("R-1", "R-2", "R-3"):
            limits_data.GO[name].set()
        await until(lambda: len(done(kernel.get(Runtime).role("Refund/support")[0], kernel.get(Log))) == 3)
