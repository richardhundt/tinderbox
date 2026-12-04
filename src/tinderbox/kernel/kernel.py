"""The kernel: it mounts plugins in the order of what they need, and
unmounts them in the reverse.

    async with Kernel({"knowledge": KnowledgeServer(...), "rest": Rest()}) as kernel:
        app = kernel.get(RestApp).build()

    await Kernel(plugins).run()        # until a task of a plugin ends

It mounts when it starts and unmounts when it stops.  No plugin is
replaced while it runs.

Starting has three steps, and stopping is their reverse:

1. each plugin is mounted;
2. each plugin is told that every plugin is mounted (``Context.ready``);
3. the tasks start.

When it stops, the tasks end first, the last one first, and only then is
any plugin unmounted: a task never runs on what another plugin has taken
away already.

Stopping does not wait for ever.  A task that is asked to end has
``grace`` seconds to do so, and is then cancelled; one that does not end
when it is cancelled is left after the same time, and the rest is
unmounted all the same.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable, Coroutine, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Self, cast

from tinderbox.kernel.events import Events
from tinderbox.kernel.plugin import Context, Plugin

GRACE = 10.0
"""How long a task has to end when it is asked to, in seconds."""

logger = logging.getLogger(__name__)


class Unmet(LookupError):
    """A plugin needs a service that no plugin provides."""


class Clash(ValueError):
    """Two plugins provide the same service."""


class Cycle(ValueError):
    """Some plugins need each other, in a circle."""


class NotProvided(LookupError):
    """A plugin did not provide a service that it says it provides, or a
    service was asked for that is not there."""


class NothingToRun(RuntimeError):
    """No plugin has a task, so there is nothing to wait for."""


class Kernel:
    """Some plugins, each under the id of its entry.

    The order is found before anything is mounted, from what each plugin
    says it needs and provides: ``Unmet``, ``Clash`` and ``Cycle`` are
    raised then.  A plugin whose mount fails is undone, the ones before
    it are unmounted, and the error is raised.
    """

    def __init__(self, plugins: Mapping[str, Plugin[Any]], *, root: str | Path = ".", grace: float = GRACE) -> None:
        self.plugins = dict(plugins)
        self.root = Path(root)
        self.grace = grace
        """How long a task has to end when it is asked to, and again when
        it is cancelled."""
        self.events = Events()
        """The events between the plugins of this kernel.  A plugin listens
        through its context, so that it stops listening when it is
        unmounted."""
        self._services: dict[type, object] = {}
        self._mounted: list[Context] = []
        self._ready: list[Callable[[], object]] = []
        self._waiting: list[tuple[Context, Callable[[], Coroutine[Any, Any, None]], Callable[[], object] | None]] = []
        self._tasks: list[tuple[str, asyncio.Task[None], Callable[[], object] | None]] = []

    # -- the order ---------------------------------------------------------------------

    def order(self) -> list[str]:
        """The ids in the order of mounting: each plugin after the ones
        that provide what it needs, and otherwise as they are listed."""
        providers: dict[type, str] = {}
        for id, plugin in self.plugins.items():
            for service in plugin.provides:
                if service in providers:
                    raise Clash(f"'{providers[service]}' and '{id}' both provide {service.__name__}")
                providers[service] = id
        after: dict[str, set[str]] = {}
        for id, plugin in self.plugins.items():
            for service in plugin.needs:
                if service not in providers:
                    raise Unmet(f"'{id}' needs {service.__name__}, and no plugin provides it")
            after[id] = {providers[service] for service in plugin.needs} - {id}
        order: list[str] = []
        while len(order) < len(after):
            ready = [id for id in after if id not in order and after[id] <= set(order)]
            if len(ready) == 0:
                left = [id for id in after if id not in order]
                raise Cycle(f"these plugins need each other in a circle: {', '.join(left)}")
            order.append(ready[0])
        return order

    # -- starting and stopping ---------------------------------------------------------

    async def start(self) -> None:
        """Mount each plugin, tell each that every plugin is mounted, and
        then start the tasks that they spawned."""
        try:
            for id in self.order():
                plugin = self.plugins[id]
                ctx = Context(self, id, plugin)
                self._mounted.append(ctx)
                await plugin.mount(ctx)
                for service in plugin.provides:
                    if service not in self._services:
                        raise NotProvided(f"'{id}' says that it provides {service.__name__}, and did not")
            for call in self._ready:
                done = call()
                if inspect.isawaitable(done):
                    await done
        except BaseException:
            await self.stop()
            raise
        for ctx, run, stop in self._waiting:
            self._tasks.append((ctx.id, asyncio.create_task(run(), name=ctx.id), stop))
        self._waiting.clear()

    async def stop(self) -> None:
        """End each task, the last one first, and then unmount each
        plugin, the last one first."""
        self._ready.clear()
        self._waiting.clear()
        while len(self._tasks) > 0:
            await self._end(*self._tasks.pop())
        while len(self._mounted) > 0:
            await self._mounted.pop().close()

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        await self.stop()

    async def run(self) -> None:
        """Start, wait until a task of a plugin ends, and stop.  An error
        of that task is raised after everything is unmounted."""
        async with self:
            if len(self._tasks) == 0:
                raise NothingToRun("no plugin has a task: there is nothing to run")
            done, _ = await asyncio.wait([task for _, task, _ in self._tasks], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()

    # -- services ----------------------------------------------------------------------

    def get[T](self, service: type[T]) -> T:
        """The service that a mounted plugin provides."""
        if service not in self._services:
            raise NotProvided(f"no mounted plugin provides {service.__name__}")
        return cast(T, self._services[service])

    def offer(self, service: type, it: object) -> Callable[[], None]:
        """Keep *it* as the service, and give what takes it away again.
        ``Context.provide`` uses this."""
        if service in self._services:
            raise Clash(f"{service.__name__} is provided already")
        self._services[service] = it

        def take_away() -> None:
            self._services.pop(service, None)

        return take_away

    def task(self, ctx: Context, run: Callable[[], Coroutine[Any, Any, None]], stop: Callable[[], object] | None) -> None:
        """Keep a task to start when every plugin is mounted and told so.
        ``Context.spawn`` uses this."""
        self._waiting.append((ctx, run, stop))

    def when_ready(self, call: Callable[[], object]) -> None:
        """Keep *call* for when every plugin is mounted.
        ``Context.ready`` uses this."""
        self._ready.append(call)

    async def _end(self, id: str, task: asyncio.Task[None], stop: Callable[[], object] | None) -> None:
        """End one task: ask it when it has a *stop*, and cancel it when
        it has none or does not end in time."""
        if stop is None:
            task.cancel()
        else:
            await self._asked(id, task, stop)
        await asyncio.wait({task}, timeout=self.grace)
        if not task.done():
            logger.error("the task of '%s' did not end when it was cancelled: it is left, and the rest is unmounted", id)
        elif not task.cancelled():
            # What the task raised is ``run``'s to report.
            task.exception()

    async def _asked(self, id: str, task: asyncio.Task[None], stop: Callable[[], object]) -> None:
        """Ask the task to end, give it the grace, and cancel it when it
        has not ended by then."""
        try:
            async with asyncio.timeout(self.grace):
                stopped = stop()
                if inspect.isawaitable(stopped):
                    await stopped
                await asyncio.wait({task})
        except TimeoutError:
            logger.warning("the task of '%s' did not end within %s seconds of being asked to: it is cancelled", id, self.grace)
            task.cancel()
