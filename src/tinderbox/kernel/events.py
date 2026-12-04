"""Events: how the parts of a deployment signal each other, after Cordis.

    @dataclass(frozen=True)
    class Parked:                      # an event is an object; its class names it
        turn: str

    events = Events()
    off = events.on(Parked, tell)      # a listener, until ``off()``
    await events.parallel(Parked("R-1"))

Whoever owns a thing fires its events, and says how by the way it fires.
The five ways are Cordis's, by Cordis's names:

    emit        every listener, in order; nothing is awaited
    parallel    every listener; what they return is awaited together
    serial      in order, each awaited, until one answers
    bail        in order, nothing awaited, until one answers
    waterfall   each listener is around the next, and the last is around
                what the owner would have done

The first two tell.  The next two ask: the first listener that answers
with something other than ``None`` or ``False`` is the answer.  The last
is how a listener changes what is there: it is handed ``next``, and it
may call it, change what it is handed or what comes back, or not call it
at all, and then what the owner would have done is not done.

A listener is put after the ones that are there, or with ``prepend``
before them: the first one hears first, and is outermost in a waterfall.

Nothing here knows the kernel.  A kernel has one ``Events`` for its
plugins (``Context.on``, ``Context.events``), and anything else can have
its own.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import Any, Protocol


class Next(Protocol):
    """What a listener of a waterfall is handed: the rest of the chain.
    With no argument the rest gets the event as it is; with one, that
    event in its place."""

    def __call__(self, event: Any = None, /) -> Awaitable[Any]: ...


def answered(value: object) -> bool:
    """Whether what a listener returned is an answer: anything but
    ``None`` and ``False``."""
    return value is not None and value is not False


class Events:
    """The listeners of some events, and the five ways to fire one."""

    def __init__(self) -> None:
        self._listeners: dict[type, list[Callable[..., Any]]] = {}

    # -- listening ---------------------------------------------------------------------

    def on[E](self, kind: type[E], listener: Callable[[E], Any] | Callable[[E, Next], Any], *, prepend: bool = False) -> Callable[[], bool]:
        """Have *listener* called for each event of the class *kind*,
        after the listeners that are there, or with *prepend* before
        them.  What comes back takes it away again, and says whether it
        was still there."""
        if not isinstance(kind, type):
            raise TypeError(f"an event is named by its class, not by {kind!r}")
        if not callable(listener):
            raise TypeError(f"a listener of {kind.__name__} is a function, not {listener!r}")
        held = self._listeners.setdefault(kind, [])
        if prepend:
            held.insert(0, listener)
        else:
            held.append(listener)

        def off() -> bool:
            for index, one in enumerate(held):
                if one is listener:
                    del held[index]
                    return True
            return False

        return off

    def once[E](self, kind: type[E], listener: Callable[[E], Any] | Callable[[E, Next], Any], *, prepend: bool = False) -> Callable[[], bool]:
        """As ``on``, for the next event of the class alone."""

        def first(*given: Any) -> Any:
            off()
            return listener(*given)

        off = self.on(kind, first, prepend=prepend)
        return off

    def listeners(self, kind: type) -> list[Callable[..., Any]]:
        """The listeners of *kind* now, the first to hear first."""
        return list(self._listeners.get(kind, ()))

    # -- telling -----------------------------------------------------------------------

    def emit(self, event: object) -> None:
        """Tell each listener of *event*, in order.  Nothing is awaited: a
        listener that is a coroutine function is a ``TypeError``, since
        what it returned would never run.  What a listener raises is
        raised here, and the ones after it are not told."""
        for listener in self.listeners(type(event)):
            self._plain(event, listener(event), "emit")

    async def parallel(self, event: object) -> None:
        """Tell each listener of *event*: each is called, in order, and
        what they return is awaited together.  Every listener is told,
        whatever another raised; then what was raised is raised as one
        ``ExceptionGroup``."""
        errors: list[Exception] = []
        waiting: list[Awaitable[Any]] = []
        for listener in self.listeners(type(event)):
            try:
                given = listener(event)
            except Exception as error:
                errors.append(error)
                continue
            if inspect.isawaitable(given):
                waiting.append(given)
        for result in await asyncio.gather(*waiting, return_exceptions=True):
            if isinstance(result, Exception):
                errors.append(result)
            elif isinstance(result, BaseException):
                raise result
        if errors:
            raise ExceptionGroup(f"{len(errors)} of the listeners of {type(event).__name__} failed", errors)

    # -- asking ------------------------------------------------------------------------

    async def serial(self, event: object) -> Any:
        """Ask each listener of *event* in order, awaiting what it
        returns, until one answers: its answer, or ``None`` when none
        did.  The listeners after it are not asked."""
        for listener in self.listeners(type(event)):
            given = listener(event)
            if inspect.isawaitable(given):
                given = await given
            if answered(given):
                return given
        return None

    def bail(self, event: object) -> Any:
        """As ``serial``, with nothing awaited: a listener that is a
        coroutine function is a ``TypeError``."""
        for listener in self.listeners(type(event)):
            given = self._plain(event, listener(event), "bail")
            if answered(given):
                return given
        return None

    # -- changing what is there --------------------------------------------------------

    async def waterfall[E](self, event: E, inner: Callable[[E], Any]) -> Any:
        """Do *inner* with *event*, with each listener of the event around
        it: the first listener is outermost.  A listener is called with
        the event and ``next``, and what it returns is what the one
        around it gets from its own ``next``.  With no listener this is
        ``inner(event)`` and nothing else.

        A listener that does not call ``next`` keeps the rest from
        running, *inner* too.  That is what a waterfall is for, and whoever
        writes such a listener answers for what is then not done."""
        waiting = self.listeners(type(event))

        async def step(at: int, now: E) -> Any:
            def onward(changed: Any = None, /) -> Awaitable[Any]:
                return step(at + 1, now if changed is None else changed)

            given = inner(now) if at == len(waiting) else waiting[at](now, onward)
            return await given if inspect.isawaitable(given) else given

        return await step(0, event)

    @staticmethod
    def _plain(event: object, given: Any, way: str) -> Any:
        if inspect.iscoroutine(given):
            given.close()
        if inspect.isawaitable(given):
            raise TypeError(f"{type(event).__name__} is fired with {way}, which awaits nothing: a listener that is a coroutine function is not called that way")
        return given
