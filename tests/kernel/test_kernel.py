"""The kernel (``docs/kernel.md``, KERNEL-1 to KERNEL-8)."""

from __future__ import annotations

import asyncio
import logging
import time

import pytest
from kernel_plugins import Bell, Desk, Fails, Needs, NeedsDesk, Provides, Recorded, Store

from tinderbox.kernel import GRACE, Clash, Context, Cycle, Kernel, NotDeclared, NothingToRun, NotProvided, Plugin, Unmet


async def test_kernel_1_plugins_are_mounted_in_the_order_of_what_they_need_and_unmounted_in_the_reverse() -> None:
    events: list[str] = []
    # Listed last first: the order is found from what each needs and provides.
    kernel = Kernel({"front": NeedsDesk(events), "desk": Needs(events), "store": Provides(events)})
    assert kernel.order() == ["store", "desk", "front"]
    async with kernel:
        assert events[-3:] == ["store mounted", "desk mounted with memory", "front mounted"]
        assert kernel.get(Desk).store is kernel.get(Store)
        events.clear()
    assert events[:2] == ["front unmounted", "desk unmounted"] and events[-1] == "store closed"
    with pytest.raises(NotProvided, match="no mounted plugin provides Store"):
        kernel.get(Store)
    # Plugins that need nothing of each other keep the order in which they are listed.
    assert Kernel({"b": Recorded([]), "a": Recorded([]), "c": Recorded([])}).order() == ["b", "a", "c"]


async def test_kernel_2_what_cannot_be_put_in_order_is_refused_before_anything_is_mounted() -> None:
    events: list[str] = []

    class NeedsBell(Recorded):
        needs = (Bell,)

    class DeskNeedsFront(Recorded):
        needs = (Bell,)
        provides = (Desk,)

    class FrontNeedsDesk(Recorded):
        needs = (Desk,)
        provides = (Bell,)

    for plugins, kind, said in (
        ({"store": Provides(events), "bell": NeedsBell(events)}, Unmet, "'bell' needs Bell, and no plugin provides it"),
        ({"one": Provides(events), "two": Provides(events)}, Clash, "'one' and 'two' both provide Store"),
        ({"store": Provides(events), "desk": DeskNeedsFront(events), "front": FrontNeedsDesk(events)}, Cycle, "need each other in a circle: desk, front"),
    ):
        with pytest.raises(kind, match=said):
            await Kernel(plugins).start()
    assert events == []


async def test_kernel_3_a_plugin_gets_and_provides_what_it_says_and_nothing_else() -> None:
    events: list[str] = []

    class Sneaks(Recorded):
        async def mount(self, ctx: Context) -> None:
            ctx.get(Store)

    class Oversteps(Recorded):
        async def mount(self, ctx: Context) -> None:
            ctx.provide(Desk, Desk(Store("x")))

    class Forgets(Recorded):
        provides = (Desk,)

        async def mount(self, ctx: Context) -> None:
            return None

    class Unwritten(Plugin):
        pass

    for plugin, kind, said in (
        (Sneaks(events), NotDeclared, "'it' asks for Store and does not say that it needs it"),
        (Oversteps(events), NotDeclared, "'it' provides Desk and does not say that it provides it"),
        (Forgets(events), NotProvided, "'it' says that it provides Desk, and did not"),
        (Unwritten(), NotImplementedError, "Unwritten has no mount"),
    ):
        kernel = Kernel({"store": Provides(events), "it": plugin})
        with pytest.raises(kind, match=said):
            await kernel.start()
        # What was mounted before it is unmounted again.
        assert events[-1] == "store closed"
        with pytest.raises(NotProvided):
            kernel.get(Store)


async def test_kernel_4_what_a_plugin_did_through_its_context_is_undone_last_first() -> None:
    events: list[str] = []
    async with Kernel({"store": Provides(events)}) as kernel:
        assert events == ["store opened", "connected", "store mounted"] and kernel.get(Store).path == "memory"
        events.clear()
    # The service goes first, then each undo, then what was entered: the reverse of the mount.
    assert events == ["async undo", "plain undo", "disconnected", "store closed"]


async def test_kernel_5_a_mount_that_fails_is_undone_with_the_ones_before_it_and_the_error_is_raised() -> None:
    events: list[str] = []
    kernel = Kernel({"store": Provides(events), "desk": Needs(events), "broken": Fails(events), "never": Recorded(events)})
    with pytest.raises(RuntimeError, match="this plugin cannot mount"):
        await kernel.start()
    mounted = events.index("desk mounted with memory")
    assert events[mounted + 1 : mounted + 3] == ["broken undone", "desk unmounted"] and events[-1] == "store closed"
    assert "never mounted" not in events


async def test_kernel_6_a_task_starts_when_every_plugin_is_mounted_and_ends_with_its_plugin(caplog: pytest.LogCaptureFixture) -> None:
    events: list[str] = []
    began = time.monotonic()
    asked = asyncio.Event()

    class Serves(Recorded):
        needs = (Store,)

        async def mount(self, ctx: Context) -> None:
            async def serve() -> None:
                # Each plugin is mounted by now, also the ones listed after this one.
                events.append(f"serving after {', '.join(sorted(e for e in events if e.endswith('mounted')))}")
                await asked.wait()
                events.append("served")

            ctx.spawn(serve, stop=asked.set)
            self.events.append(f"{ctx.id} mounted")

    class Watches(Recorded):
        async def mount(self, ctx: Context) -> None:
            async def watch() -> None:
                try:
                    await asyncio.Event().wait()
                finally:
                    events.append("watch cancelled")

            ctx.spawn(watch)
            self.events.append(f"{ctx.id} mounted")

    async with Kernel({"web": Serves(events), "store": Provides(events), "watch": Watches(events)}):
        assert "serving after store mounted, watch mounted, web mounted" not in events
        await asyncio.sleep(0)
        assert "serving after store mounted, watch mounted, web mounted" in events
    # With a stop, the task is asked to end and is waited for; with none, it is cancelled at once.
    assert "served" in events and "watch cancelled" in events and events[-1] == "store closed"
    # Neither had to be given up on, and nothing waited for the grace.
    assert caplog.records == [] and time.monotonic() - began < 2

    # ``run`` waits for the first task that ends, unmounts, and raises what the task raised.
    class Ends(Recorded):
        async def mount(self, ctx: Context) -> None:
            async def once() -> None:
                self.events.append("ran")

            ctx.spawn(once)

    class Breaks(Recorded):
        async def mount(self, ctx: Context) -> None:
            async def once() -> None:
                raise OSError("the port is taken")

            ctx.spawn(once)
            ctx.defer(lambda: self.events.append("breaks unmounted"))

    events.clear()
    await Kernel({"ends": Ends(events), "watch": Watches(events)}).run()
    assert events == ["watch mounted", "ran", "watch cancelled"]
    events.clear()
    with pytest.raises(OSError, match="the port is taken"):
        await Kernel({"breaks": Breaks(events)}).run()
    assert events == ["breaks unmounted"]
    with pytest.raises(NothingToRun):
        await Kernel({"store": Provides(events)}).run()
    assert events[-1] == "store closed"


async def test_kernel_7_a_kernel_can_be_started_again_and_a_service_is_one_at_a_time() -> None:
    events: list[str] = []
    kernel = Kernel({"store": Provides(events), "desk": Needs(events)})
    for _ in range(2):
        async with kernel:
            assert kernel.get(Store).path == "memory"
            with pytest.raises(Clash, match="Store is provided already"):
                kernel.offer(Store, Store("another"))
    assert events.count("store opened") == 2 and events.count("store closed") == 2


async def test_kernel_8_a_task_that_does_not_end_when_it_is_asked_is_cancelled_after_the_grace_and_the_rest_is_unmounted(caplog: pytest.LogCaptureFixture) -> None:
    events: list[str] = []

    class Slow(Recorded):
        """Its stop does not end its task."""

        async def mount(self, ctx: Context) -> None:
            async def wait() -> None:
                try:
                    await asyncio.Event().wait()
                finally:
                    events.append("slow cancelled")

            assert ctx.grace == 0.05
            ctx.spawn(wait, stop=lambda: events.append("slow asked"))

    class Hangs(Recorded):
        """Its stop is a coroutine that never returns."""

        async def mount(self, ctx: Context) -> None:
            async def wait() -> None:
                try:
                    await asyncio.Event().wait()
                finally:
                    events.append("hangs cancelled")

            async def stop() -> None:
                events.append("hangs asked")
                await asyncio.Event().wait()

            ctx.spawn(wait, stop=stop)

    class Stubborn(Recorded):
        """Its task takes no notice of the first time that it is cancelled."""

        async def mount(self, ctx: Context) -> None:
            async def wait() -> None:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    events.append("stubborn refused")
                    await asyncio.Event().wait()

            ctx.spawn(wait)

    kernel = Kernel({"store": Provides(events), "slow": Slow(events), "hangs": Hangs(events), "stubborn": Stubborn(events)}, grace=0.05)
    assert Kernel({}).grace == GRACE == 10.0
    with caplog.at_level(logging.WARNING, logger="tinderbox.kernel.kernel"):
        began = time.monotonic()
        # A kernel that waited for ever would hang here: the limit makes that a failure.
        async with asyncio.timeout(5):
            async with kernel:
                await asyncio.sleep(0)
        took = time.monotonic() - began
    # Each was given the grace and no more, and the plugin that was mounted first is unmounted all the same.
    assert 0.1 <= took < 1.0
    assert events.index("stubborn refused") < events.index("hangs asked") < events.index("hangs cancelled") < events.index("slow asked") < events.index("slow cancelled")
    assert events[-1] == "store closed"
    said = [(record.levelname, record.getMessage()) for record in caplog.records]
    assert said == [
        ("ERROR", "the task of 'stubborn' did not end when it was cancelled: it is left, and the rest is unmounted"),
        ("WARNING", "the task of 'hangs' did not end within 0.05 seconds of being asked to: it is cancelled"),
        ("WARNING", "the task of 'slow' did not end within 0.05 seconds of being asked to: it is cancelled"),
    ]
