"""Events: how the parts of a deployment signal each other, after Cordis.

    @dataclass(frozen=True)
    class TurnParked(Told):            # an event is an object; its class names it,
        turn: str                      # and says how it is fired

    events = Events()
    off = events.on(TurnParked, tell)  # a listener, until ``off()``
    await events.parallel(TurnParked("R-1"))

Whoever owns a thing fires its events.  The five ways of firing are
Cordis's, by Cordis's names, and the class of an event says which are
its own:

    Told        emit        every listener, in order; nothing is awaited
                parallel    every listener; what they return is awaited together
    Question    serial      in order, each awaited, until one answers
                bail        in order, nothing awaited, until one answers
    Around      waterfall   each listener is around the next, and the last is
                            around what the owner would have done

An event that is ``Told`` tells.  A ``Question`` asks: the first listener
that answers with something other than ``None`` or ``False`` is the
answer.  ``Around`` is how a listener changes what is there: it is handed
``next``, and it may call it, change what it is handed or what comes back,
or not call it at all, and then what the owner would have done is not
done.

So a listener's shape follows from the class that it listens to: one
argument, the event, or two for an event that it is around.  One of
another shape is refused when it is put on, and an event that is fired
another way than its class says is refused when it is fired.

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
from typing import Any, Protocol, overload


class Told:
    """An event that tells: its listeners are called with it, and what
    they return is nothing to whoever fired.  Fired with ``emit`` or
    ``parallel``."""

    __slots__ = ()


class Question[R]:
    """An event that asks: its listeners are called with it in order, and
    the first that answers with something other than ``None`` or ``False``
    has answered, with an *R*.  Fired with ``serial`` or ``bail``."""

    __slots__ = ()


class Around[R]:
    """An event that a listener is around: it is called with the event and
    ``next``, and what the outermost listener returns, an *R*, is what
    whoever fired gets in place of what it would have done.  Fired with
    ``waterfall``."""

    __slots__ = ()


WAYS: dict[type, tuple[str, ...]] = {Told: ("emit", "parallel"), Question: ("serial", "bail"), Around: ("waterfall",)}
"""The ways in which an event of each kind is fired."""


class Next[E = Any](Protocol):
    """What a listener of a waterfall is handed: the rest of the chain.
    With no argument the rest gets the event as it is; with one, that
    event in its place."""

    def __call__(self, event: E | None = None, /) -> Awaitable[Any]: ...


type Off = Callable[[], bool]
"""What takes a listener away again: whether it was still there."""


def answered(value: object) -> bool:
    """Whether what a listener returned is an answer: anything but
    ``None`` and ``False``."""
    return value is not None and value is not False


def kind_of(event: type) -> type:
    """Which of ``Told``, ``Question`` and ``Around`` the class *event*
    is: an event is one of the three, and only one."""
    found = [kind for kind in WAYS if isinstance(event, type) and issubclass(event, kind)]
    if len(found) != 1:
        name = event.__name__ if isinstance(event, type) else repr(event)
        raise TypeError(f"an event is named by its class, which is Told, a Question or Around: {name} is {'none' if len(found) == 0 else 'more than one'} of them")
    return found[0]


def takes(listener: Callable[..., Any], count: int) -> bool:
    """Whether *listener* can be called with *count* arguments.  One whose
    arguments cannot be read, as some that are built in, is taken to."""
    try:
        parameters = inspect.signature(listener).parameters.values()
    except (TypeError, ValueError):
        return True
    positional = [one for one in parameters if one.kind in (one.POSITIONAL_ONLY, one.POSITIONAL_OR_KEYWORD)]
    needed = sum(1 for one in positional if one.default is one.empty)
    needed_by_name = any(one.kind is one.KEYWORD_ONLY and one.default is one.empty for one in parameters)
    any_number = any(one.kind is one.VAR_POSITIONAL for one in parameters)
    return not needed_by_name and needed <= count and (any_number or count <= len(positional))


class Events:
    """The listeners of some events, and the five ways to fire one."""

    def __init__(self) -> None:
        self._listeners: dict[type, list[Callable[..., Any]]] = {}

    # -- listening ---------------------------------------------------------------------

    @overload
    def on[E: Told | Question[Any]](self, kind: type[E], listener: Callable[[E], object], *, prepend: bool = False) -> Off: ...

    @overload
    def on[E: Around[Any]](self, kind: type[E], listener: Callable[[E, Next[E]], object], *, prepend: bool = False) -> Off: ...

    def on(self, kind: type, listener: Callable[..., Any], *, prepend: bool = False) -> Off:
        """Have *listener* called for each event of the class *kind*,
        after the listeners that are there, or with *prepend* before
        them.  It takes the event, and ``next`` as well for an event that
        it is around: one of another shape is a ``TypeError`` now, and not
        when the event is fired.  What comes back takes it away again, and
        says whether it was still there."""
        self._fits(kind, listener)
        return self._put(kind, listener, prepend)

    @overload
    def once[E: Told | Question[Any]](self, kind: type[E], listener: Callable[[E], object], *, prepend: bool = False) -> Off: ...

    @overload
    def once[E: Around[Any]](self, kind: type[E], listener: Callable[[E, Next[E]], object], *, prepend: bool = False) -> Off: ...

    def once(self, kind: type, listener: Callable[..., Any], *, prepend: bool = False) -> Off:
        """As ``on``, for the next event of the class alone."""
        self._fits(kind, listener)

        def first(*given: Any) -> Any:
            off()
            return listener(*given)

        off = self._put(kind, first, prepend)
        return off

    def listeners(self, kind: type) -> list[Callable[..., Any]]:
        """The listeners of *kind* now, the first to hear first."""
        return list(self._listeners.get(kind, ()))

    @staticmethod
    def _fits(kind: type, listener: Callable[..., Any]) -> None:
        way = kind_of(kind)
        if not callable(listener):
            raise TypeError(f"a listener of {kind.__name__} is a function, not {listener!r}")
        count = 2 if way is Around else 1
        if not takes(listener, count):
            shape = "the event and next: it is around the event" if way is Around else "the event alone"
            raise TypeError(f"a listener of {kind.__name__} takes {shape}; {getattr(listener, '__qualname__', listener)!s} does not")

    def _put(self, kind: type, listener: Callable[..., Any], prepend: bool) -> Off:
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

    @staticmethod
    def _fired(event: object, kind: type, way: str) -> None:
        if not isinstance(event, kind):
            own = " or ".join(WAYS[kind_of(type(event))])
            raise TypeError(f"{type(event).__name__} is fired with {own}, not with {way}")

    # -- telling -----------------------------------------------------------------------

    def emit(self, event: Told) -> None:
        """Tell each listener of *event*, in order.  Nothing is awaited: a
        listener that is a coroutine function is a ``TypeError``, since
        what it returned would never run.  What a listener raises is
        raised here, and the ones after it are not told."""
        self._fired(event, Told, "emit")
        for listener in self.listeners(type(event)):
            self._plain(event, listener(event), "emit")

    async def parallel(self, event: Told) -> None:
        """Tell each listener of *event*: each is called, in order, and
        what they return is awaited together.  Every listener is told,
        whatever another raised; then what was raised is raised as one
        ``ExceptionGroup``."""
        self._fired(event, Told, "parallel")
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

    async def serial[R](self, event: Question[R]) -> R | None:
        """Ask each listener of *event* in order, awaiting what it
        returns, until one answers: its answer, or ``None`` when none
        did.  The listeners after it are not asked."""
        self._fired(event, Question, "serial")
        for listener in self.listeners(type(event)):
            given = listener(event)
            if inspect.isawaitable(given):
                given = await given
            if answered(given):
                return given
        return None

    def bail[R](self, event: Question[R]) -> R | None:
        """As ``serial``, with nothing awaited: a listener that is a
        coroutine function is a ``TypeError``."""
        self._fired(event, Question, "bail")
        for listener in self.listeners(type(event)):
            given = self._plain(event, listener(event), "bail")
            if answered(given):
                return given
        return None

    # -- changing what is there --------------------------------------------------------

    async def waterfall[R](self, event: Around[R], inner: Callable[[Any], Awaitable[R] | R]) -> R:
        """Do *inner* with *event*, with each listener of the event around
        it: the first listener is outermost.  A listener is called with
        the event and ``next``, and what it returns is what the one
        around it gets from its own ``next``.  With no listener this is
        ``inner(event)`` and nothing else.

        A listener that does not call ``next`` keeps the rest from
        running, *inner* too.  That is what a waterfall is for, and whoever
        writes such a listener answers for what is then not done."""
        self._fired(event, Around, "waterfall")
        waiting = self.listeners(type(event))

        async def step(at: int, now: Any) -> Any:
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
