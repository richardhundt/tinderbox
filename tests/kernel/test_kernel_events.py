"""The events of the kernel (``docs/kernel.md``, KERNEL-10 to KERNEL-15)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import Any

import pytest

from tinderbox.kernel import Context, Events, Kernel, Next, Plugin, answered


@dataclass(frozen=True)
class Parked:
    turn: str


@dataclass(frozen=True)
class Other:
    turn: str


def test_kernel_10_a_listener_hears_the_events_of_one_class_in_the_order_of_listening_until_it_is_taken_away() -> None:
    events, heard = Events(), []
    off_a = events.on(Parked, lambda event: heard.append(("a", event.turn)))
    events.on(Parked, lambda event: heard.append(("b", event.turn)))
    events.on(Other, lambda event: heard.append(("other", event.turn)))
    # Before the ones that are there: it hears first.
    off_c = events.on(Parked, lambda event: heard.append(("c", event.turn)), prepend=True)
    events.emit(Parked("R-1"))
    assert heard == [("c", "R-1"), ("a", "R-1"), ("b", "R-1")] and len(events.listeners(Parked)) == 3
    # Taken away: it hears no more.  What takes it away says whether it was still there.
    assert off_a() is True and off_a() is False and off_c() is True
    heard.clear()
    events.emit(Parked("R-2"))
    events.emit(Other("R-3"))
    assert heard == [("b", "R-2"), ("other", "R-3")]
    # An event with no listener is fired, and nothing happens.
    events.emit(object())
    # One function can listen twice, and is taken away once for each time.
    def twice(event: Parked) -> None:
        heard.append(("twice", event.turn))

    first, second = events.on(Parked, twice), events.on(Parked, twice)
    assert first() is True and len(events.listeners(Parked)) == 2 and second() is True and second() is False
    # For the next event alone.
    heard.clear()
    events.once(Parked, lambda event: heard.append(("once", event.turn)))
    events.emit(Parked("R-4"))
    events.emit(Parked("R-5"))
    assert heard == [("b", "R-4"), ("once", "R-4"), ("b", "R-5")]
    # A listener that is taken away while an event is told does not keep the one after it from hearing.
    heard.clear()
    events.once(Parked, lambda event: heard.append(("once", event.turn)))
    off_after = events.on(Parked, lambda event: heard.append(("after", event.turn)))
    events.emit(Parked("R-6"))
    assert heard == [("b", "R-6"), ("once", "R-6"), ("after", "R-6")] and off_after() is True
    # An event is named by its class, and a listener is a function.
    with pytest.raises(TypeError, match="an event is named by its class"):
        events.on(Parked("R-1"), print)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="a listener of Parked is a function"):
        events.on(Parked, "tell")  # type: ignore[arg-type]


async def test_kernel_11_emit_tells_each_listener_and_awaits_nothing_and_parallel_awaits_them_together() -> None:
    events, heard = Events(), []

    async def slow(event: Parked) -> None:
        await asyncio.sleep(0.01)
        heard.append(("slow", event.turn))

    def plain(event: Parked) -> None:
        heard.append(("plain", event.turn))

    def broken(event: Parked) -> None:
        raise OSError("the disk is full")

    async def late(event: Parked) -> None:
        await asyncio.sleep(0)
        raise ValueError("too late")

    events.on(Parked, slow)
    events.on(Parked, broken)
    events.on(Parked, late)
    events.on(Parked, plain)
    # Every listener is told, whatever another raised; what was raised comes as one group.
    with pytest.raises(ExceptionGroup, match="2 of the listeners of Parked failed") as raised:
        await events.parallel(Parked("R-1"))
    assert heard == [("plain", "R-1"), ("slow", "R-1")] and sorted(type(error).__name__ for error in raised.value.exceptions) == ["OSError", "ValueError"]
    # With nothing that fails, nothing is raised; with no listener, nothing happens.
    quiet = Events()
    quiet.on(Parked, slow)
    quiet.on(Parked, plain)
    await quiet.parallel(Parked("R-2"))
    await quiet.parallel(Other("R-2"))
    assert heard[-2:] == [("plain", "R-2"), ("slow", "R-2")]

    # ``emit`` awaits nothing: a listener that is a coroutine function is refused, since it would never run.
    with pytest.raises(TypeError, match="Parked is fired with emit, which awaits nothing"):
        quiet.emit(Parked("R-3"))
    # What a listener raises is raised, and the ones after it are not told.
    strict, told = Events(), []
    strict.on(Parked, broken)
    strict.on(Parked, lambda event: told.append(event.turn))
    with pytest.raises(OSError, match="the disk is full"):
        strict.emit(Parked("R-4"))
    assert told == []


async def test_kernel_12_serial_and_bail_ask_in_order_until_one_answers() -> None:
    events, asked = Events(), []

    def nothing(event: Parked) -> None:
        asked.append("nothing")

    def no(event: Parked) -> bool:
        asked.append("no")
        return False

    async def later(event: Parked) -> str:
        asked.append("later")
        await asyncio.sleep(0)
        return f"later:{event.turn}"

    def never(event: Parked) -> str:
        asked.append("never")
        return "never"

    for listener in (nothing, no, later, never):
        events.on(Parked, listener)
    # Neither ``None`` nor ``False`` is an answer.  The first that answers is the answer, and the rest are not asked.
    assert await events.serial(Parked("R-1")) == "later:R-1" and asked == ["nothing", "no", "later"]
    assert await events.serial(Other("R-1")) is None
    assert answered(0) and answered("") and not answered(None) and not answered(False)
    # ``bail`` is the same with nothing awaited.
    plain, asked_plain = Events(), []
    plain.on(Parked, lambda event: asked_plain.append("first"))
    plain.on(Parked, lambda event: 0)
    plain.on(Parked, lambda event: asked_plain.append("third"))
    assert plain.bail(Parked("R-2")) == 0 and asked_plain == ["first"] and plain.bail(Other("R-2")) is None
    with pytest.raises(TypeError, match="Parked is fired with bail, which awaits nothing"):
        events.bail(Parked("R-3"))
    # A listener that is put before the others answers first.
    events.on(Parked, lambda event: "mine", prepend=True)
    assert await events.serial(Parked("R-4")) == "mine"


async def test_kernel_13_a_waterfall_puts_each_listener_around_the_next_and_the_last_around_what_would_be_done() -> None:
    events, trace = Events(), []

    def inner(event: Parked) -> str:
        trace.append(f"inner {event.turn}")
        return f"done {event.turn}"

    # With no listener it is what would have been done, and nothing else.
    assert await events.waterfall(Parked("R-1"), inner) == "done R-1" and trace == ["inner R-1"]

    async def outer(event: Parked, next: Next) -> str:
        trace.append("outer in")
        result = await next()
        trace.append("outer out")
        return f"[{result}]"

    async def middle(event: Parked, next: Next) -> str:
        trace.append("middle in")
        # It hands another event on, and changes what comes back.
        result = await next(replace(event, turn=event.turn + "'"))
        return result.upper()

    events.on(Parked, outer)
    events.on(Parked, middle)
    trace.clear()
    assert await events.waterfall(Parked("R-2"), inner) == "[DONE R-2']"
    assert trace == ["outer in", "middle in", "inner R-2'", "outer out"]

    # A listener that does not call ``next`` keeps the rest from running, what would have been done too.
    def instead(event: Parked, next: Next) -> str:
        trace.append("instead")
        return "mine"

    off = events.on(Parked, instead, prepend=True)
    trace.clear()
    assert await events.waterfall(Parked("R-3"), inner) == "mine" and trace == ["instead"]
    off()
    # What would have been done may be a coroutine function, and a listener a plain function that hands on what ``next`` gives.
    async def slow(event: Parked) -> str:
        await asyncio.sleep(0)
        return f"slow {event.turn}"

    plain = Events()
    plain.on(Parked, lambda event, next: next())
    assert await plain.waterfall(Parked("R-4"), slow) == "slow R-4"
    # What a listener or the inner raises is raised to whoever fired, through the listeners around it.
    def fails(event: Parked) -> str:
        raise OSError("no")

    seen: list[str] = []

    async def watches(event: Parked, next: Next) -> Any:
        try:
            return await next()
        except OSError as error:
            seen.append(str(error))
            raise

    plain.on(Parked, watches, prepend=True)
    with pytest.raises(OSError, match="no"):
        await plain.waterfall(Parked("R-5"), fails)
    assert seen == ["no"]


async def test_kernel_14_a_plugin_listens_through_its_context_until_it_is_unmounted() -> None:
    heard: list[str] = []

    class Listens(Plugin):
        async def mount(self, ctx: Context) -> None:
            ctx.on(Parked, lambda event: heard.append(f"{ctx.id} {event.turn}"))

    class First(Plugin):
        async def mount(self, ctx: Context) -> None:
            ctx.on(Parked, lambda event: heard.append(f"{ctx.id} {event.turn}"), prepend=True)
            # What comes back takes the listener away before the plugin is unmounted.
            off = ctx.on(Other, lambda event: heard.append("other"))
            assert off() is True

    class Fires(Plugin):
        async def mount(self, ctx: Context) -> None:
            self.events = ctx.events

    fires = Fires()
    kernel = Kernel({"a": Listens(), "b": Listens(), "first": First(), "fires": fires})
    async with kernel:
        # One set of events for the plugins of a kernel: a plugin fires, and the others hear, in the order of listening.
        assert fires.events is kernel.events
        fires.events.emit(Parked("R-1"))
        fires.events.emit(Other("R-1"))
        assert heard == ["first R-1", "a R-1", "b R-1"]
    # Unmounted: nobody listens.
    assert kernel.events.listeners(Parked) == [] and kernel.events.listeners(Other) == []
    kernel.events.emit(Parked("R-2"))
    assert len(heard) == 3
    # Started again, they listen again, once each.
    async with kernel:
        kernel.events.emit(Parked("R-3"))
    assert heard[3:] == ["first R-3", "a R-3", "b R-3"]


async def test_kernel_15_a_mount_that_fails_leaves_no_listener() -> None:
    class Listens(Plugin):
        async def mount(self, ctx: Context) -> None:
            ctx.on(Parked, print)

    class Fails(Plugin):
        async def mount(self, ctx: Context) -> None:
            ctx.on(Parked, print)
            raise OSError("no")

    kernel = Kernel({"a": Listens(), "b": Fails()})
    with pytest.raises(OSError):
        await kernel.start()
    assert kernel.events.listeners(Parked) == []
