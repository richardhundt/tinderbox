"""A plugin, and the context that it is handed.

    class WebServer(Plugin[WebServerConfig]):
        needs = (RestApp,)

        async def mount(self, ctx: Context) -> None:
            app = ctx.get(RestApp)
            ctx.spawn(lambda: self.serve(app), stop=self.stop)

A plugin says which services it needs and which it provides, has settings
of a type of its own, and has one step: ``mount``.  Whatever it does there
goes through the context, which remembers it, so that it is all undone
when the plugin is unmounted.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Coroutine
from contextlib import AbstractAsyncContextManager, AbstractContextManager, AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, TypeVar, cast, get_args, get_origin

from pydantic import BaseModel, ConfigDict

from tinderbox.kernel.events import Events, Next

if TYPE_CHECKING:
    from tinderbox.kernel.kernel import Kernel


class NotDeclared(LookupError):
    """A plugin asked for a service that it does not say it needs, or
    provided one that it does not say it provides."""


class PluginConfig(BaseModel):
    """The settings of a plugin.  A plugin with settings has a subclass; a
    member that is not known is refused."""

    model_config = ConfigDict(extra="forbid")


class Plugin[C: PluginConfig = PluginConfig]:
    """A unit that a kernel mounts.

    ``needs`` are the services that it must be given, and ``provides`` the
    ones that it gives, each named by its type.  The kernel reads both
    before anything is mounted, to find the order.  The type of its
    settings is the one that the class is written with:
    ``class WebServer(Plugin[WebServerConfig])``.  A base of several
    plugins is written with a type parameter for it first, whose default
    is the settings of the base, and a plugin with its own:
    ``class AgentRole(RoleFiller[AgentConfig])``.
    """

    needs: ClassVar[tuple[type, ...]] = ()
    provides: ClassVar[tuple[type, ...]] = ()
    Config: ClassVar[type[PluginConfig]] = PluginConfig
    """The type of the settings, read from the class as it is written."""

    def __init_subclass__(cls, **more: Any) -> None:
        super().__init_subclass__(**more)
        for base in getattr(cls, "__orig_bases__", ()):
            origin, given = get_origin(base), get_args(base)
            # ``Plugin[Settings]``, or a base of plugins that is written with the settings of each: ``RoleFiller[Settings]``.
            if not (isinstance(origin, type) and issubclass(origin, Plugin) and len(given) > 0):
                continue
            settings = given[0]
            if isinstance(settings, TypeVar):
                # The base itself, ``RoleFiller[C: RoleConfig = RoleConfig](Plugin[C])``: the default of its parameter.
                settings = settings.__default__
            if isinstance(settings, type):
                cls.Config = settings

    def __init__(self, config: C | None = None) -> None:
        self.config: C = config if config is not None else cast(C, self.Config())

    async def mount(self, ctx: Context) -> None:
        """Take what is needed from *ctx*, and register what this plugin
        adds through it."""
        raise NotImplementedError(f"{type(self).__name__} has no mount")


class Context:
    """What a plugin is handed when it is mounted.

    Everything that a plugin adds goes through here, and is taken away in
    the reverse order when the plugin is unmounted: a service that it
    provided, whatever it entered, each undo that it deferred, each event
    that it listened to.  A task that
    it spawned has ended by then: the tasks of every plugin end before any
    plugin is unmounted.
    """

    def __init__(self, kernel: Kernel, id: str, plugin: Plugin[Any]) -> None:
        self._kernel = kernel
        self._plugin = plugin
        self._stack = AsyncExitStack()
        self.id = id
        """The id of the entry that mounted this plugin."""
        self.root: Path = kernel.root
        """The directory that a path in the settings is taken from."""
        self.grace: float = kernel.grace
        """How long a task of this plugin has to end when it is asked to.
        A plugin hands it on to what it runs, so that both give up
        together."""

    def get[T](self, service: type[T]) -> T:
        """The service, which this plugin says it needs."""
        if service not in self._plugin.needs:
            raise NotDeclared(f"'{self.id}' asks for {service.__name__} and does not say that it needs it")
        return self._kernel.get(service)

    def provide[T](self, service: type[T], it: T) -> None:
        """Give *it* as the service, until this plugin is unmounted."""
        if service not in self._plugin.provides:
            raise NotDeclared(f"'{self.id}' provides {service.__name__} and does not say that it provides it")
        self._stack.callback(self._kernel.offer(service, it))

    async def enter[T](self, managed: AbstractAsyncContextManager[T] | AbstractContextManager[T]) -> T:
        """Enter *managed*, and leave it when this plugin is unmounted."""
        if isinstance(managed, AbstractAsyncContextManager):
            return await self._stack.enter_async_context(managed)
        return self._stack.enter_context(managed)

    @property
    def events(self) -> Events:
        """The events between the plugins of this kernel: a plugin fires
        its own here."""
        return self._kernel.events

    def on[E](self, kind: type[E], listener: Callable[[E], Any] | Callable[[E, Next], Any], *, prepend: bool = False) -> Callable[[], bool]:
        """Have *listener* called for each event of the class *kind*,
        until this plugin is unmounted: after the listeners that are
        there, or with *prepend* before them.  How it is called is as the
        owner of the event fires it (``Events``): for a waterfall, with
        ``next`` as well.  What comes back takes it away sooner."""
        off = self._kernel.events.on(kind, listener, prepend=prepend)
        self._stack.callback(off)
        return off

    def defer(self, undo: Callable[[], object]) -> None:
        """Call *undo* when this plugin is unmounted.  It may be a
        coroutine function."""

        async def run() -> None:
            done = undo()
            if inspect.isawaitable(done):
                await done

        self._stack.push_async_callback(run)

    def ready(self, call: Callable[[], object]) -> None:
        """Call *call* when every plugin is mounted, before any task
        starts.  It may be a coroutine function.  A plugin does here what
        needs what the others registered: what was offered to it is all
        there, whatever the order of the plugins.  What it does through
        this context then is undone at unmount like the rest, and a call
        that fails is as a mount that fails: nothing starts."""
        self._kernel.when_ready(call)

    def spawn(self, run: Callable[[], Coroutine[Any, Any, None]], *, stop: Callable[[], object] | None = None) -> None:
        """Run the coroutine of *run* as a task, once every plugin is
        mounted and told so.  When the kernel stops, *stop* is called and
        the task has ``grace`` seconds to end before it is cancelled; with
        no *stop*, the task is cancelled at once.  That is before any
        plugin is unmounted, so the task ends on what it started on."""
        self._kernel.task(self, run, stop)

    async def close(self) -> None:
        """Undo what the plugin did through this context, last first."""
        await self._stack.aclose()
