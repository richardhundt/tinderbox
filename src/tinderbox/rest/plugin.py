"""Firebox plugins exposing the HTTP surface, route groups, and web server.

Example deployment entries::

    - id: rest
      name: rest                    # provides RestApp with authentication and runtime gate nouns
    - id: turns
      name: runtime-routes          # turns, message submission, parked turns, and consumers
    - id: knowledge-routes
      name: knowledge-routes        # knowledge-base and administration endpoints
    - id: events
      name: event-routes            # runtime log SSE stream
    - id: trajectories
      name: trajectory-routes       # agent trajectory history and SSE stream
    - id: session
      name: session                 # HttpOnly cookie sessions for browser clients
    - id: cors
      name: cors                    # allowed cross-origin browser frontends
      config:
        origins: ["http://localhost:5173"]
    - id: webserver
      name: webserver
      config:
        host: 127.0.0.1
        port: 8765
    - id: acme
      name: mount                   # isolated plugin group mounted under a path prefix
      config:
        path: /acme
        root: tenants/acme
        include: tenant.yml

``Rest`` provides ``RestApp`` with authentication routes. Route plugins attach
their routers and share backing services on that ``RestApp``, so the configured
plugins determine which endpoints are exposed. ``WebServer`` serves
``RestApp.serving()`` via Uvicorn, picking up mounted or unmounted plugins on
subsequent requests while the server is running without a restart.

Authentication requires an ``Identity`` and scope resolution requires a
``Gate``. A knowledge service provides both from its directory; ``IdentityPlugin``
and ``GatePlugin`` provide standalone instances for deployments without a
knowledge service.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from fastapi import APIRouter, FastAPI
from pydantic import Field, field_validator
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.types import Receive, Scope, Send

from tinderbox.gate import Gate
from tinderbox.identity import Identity
from firebox import Context, Events, GroupConfig, GroupOf, Plugin, PluginConfig, Told
from tinderbox.rest import consumers, events, session, trajectories, turns
from tinderbox.rest.app import KNOWLEDGE_ROUTERS, SUMMARY, TITLE, app_over
from tinderbox.rest.browser import COOKIE, Origins, Sessions, origin
from tinderbox.runtime import NOUNS, OWNER, Feed, Recorder, Runtime
from tinderbox.runtime import trajectory as kept
from tinderbox.service import KnowledgeService


@dataclass(frozen=True)
class AppClosing(Told):
    """Event emitted before the web server stops serving ``app``.

    Long-lived routes such as SSE streams listen for this event and close open
    responses immediately so server shutdown does not stall waiting on them.

    Attributes:
        app: The ``RestApp`` instance being shut down.
    """

    app: RestApp


class InvalidMountPathError(ValueError):
    """Raised when a mount path is not of the form ``/acme`` or ``/clients/acme``."""


class MountPathConflictError(ValueError):
    """Raised when another sub-application is already mounted at the target path."""


def mount_path(text: str) -> str:
    """Validate a sub-application mount path.

    Args:
        text: Candidate path prefix. Must start with ``/``, not end with ``/``,
            and contain no empty, ``.``, or ``..`` segments.

    Returns:
        The validated path string unchanged.

    Raises:
        InvalidMountPathError: If ``text`` violates any path constraint.
    """
    parts = text.split("/")[1:]
    if not text.startswith("/") or len(parts) == 0 or any(part in ("", ".", "..") for part in parts):
        raise InvalidMountPathError(f"an app is mounted under a path such as /acme, not under {text!r}")
    return text


class DynamicAsgiApp:
    """Dynamic ASGI wrapper that tracks live mutations to a ``RestApp``.

    Lazily rebuilds the underlying ``FastAPI`` application whenever
    ``RestApp.version`` changes so new routes, services, middleware, and
    mounted sub-apps take effect on subsequent requests. In-flight requests
    continue running against the application snapshot that accepted them.

    Args:
        rest: The ``RestApp`` instance to track.
    """

    def __init__(self, rest: RestApp) -> None:
        self.rest = rest
        self._app: FastAPI | None = None
        self._version = -1

    def app(self) -> FastAPI:
        """Return the current ``FastAPI`` snapshot, rebuilding it if ``RestApp.version`` changed."""
        if self._app is None or self._version != self.rest.version:
            self._version, self._app = self.rest.version, self.rest.build()
        return self._app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app()(scope, receive, send)


class RestApp:
    """Mutable HTTP application registry to which plugins attach routes and services.

    :meth:`build` returns a point-in-time ``FastAPI`` snapshot, while
    :meth:`serving` returns a :class:`DynamicAsgiApp` ASGI wrapper that rebuilds on
    change so plugins mounted or unmounted at runtime take effect on the next
    request.

    Sub-applications can be mounted under path prefixes via :meth:`mount`. Each
    mounted app keeps its own authentication, services, and middleware without
    needing to know its external mount path.

    Args:
        identity: Identity provider for caller authentication.
        gate: Gate for resolving role scopes.
        title: OpenAPI document title.
        summary: OpenAPI document summary.
    """

    def __init__(self, identity: Identity, gate: Gate, *, title: str = TITLE, summary: str = SUMMARY) -> None:
        self.identity = identity
        self.gate = gate
        self.title = title
        self.summary = summary
        self.routers: list[APIRouter] = []
        self.services: dict[type, object] = {}
        self.middleware: list[Middleware] = []
        self.mounted: dict[str, RestApp] = {}
        """Sub-applications mounted under path prefixes of this app."""
        self.version = 0
        """Monotonic mutation counter; ``DynamicAsgiApp`` rebuilds the ASGI app whenever
        this value changes."""
        self._served = DynamicAsgiApp(self)

    @contextmanager
    def include(self, router: APIRouter) -> Iterator[None]:
        """Include ``router`` in the application for the duration of the context.

        Routes require authentication if they declare a dependency from
        ``tinderbox.rest.deps`` (``Caller``, ``ScopedKnowledge``, ``Admin``,
        ``RoleDep``, ``OperatorDep``, or ``Watcher``).
        """
        self.routers.append(router)
        self.version += 1
        try:
            yield
        finally:
            self.routers.remove(router)
            self.version += 1

    @contextmanager
    def share[T](self, kind: type[T], service: T) -> Iterator[None]:
        """Register ``service`` under ``kind`` for dependency injection until exit.

        At most one service may be registered per ``kind``.

        Raises:
            ValueError: If a service of type ``kind`` is already registered.
        """
        if kind in self.services:
            raise ValueError(f"the app has a {kind.__name__} already")
        self.services[kind] = service
        self.version += 1
        try:
            yield
        finally:
            self.services.pop(kind, None)
            self.version += 1

    @contextmanager
    def wrap(self, middleware: Middleware) -> Iterator[None]:
        """Wrap the application in ``middleware`` for the duration of the context.

        Middleware runs around every request and response (including error
        responses), with the first registered middleware outermost.
        """
        self.middleware.append(middleware)
        self.version += 1
        try:
            yield
        finally:
            self.middleware.remove(middleware)
            self.version += 1

    @contextmanager
    def mount(self, path: str, app: RestApp) -> Iterator[None]:
        """Mount ``app`` under ``path`` for the duration of the context.

        For example, mounting at ``/acme`` exposes ``app``'s ``/turns`` route
        at ``/acme/turns``. If this parent app defines a route colliding with
        a path under ``path``, the parent's route matches first.

        Raises:
            InvalidMountPathError: If ``path`` is invalid or ``app`` is ``self``.
            MountPathConflictError: If another sub-application is already mounted at ``path``.
        """
        path = mount_path(path)
        if path in self.mounted:
            raise MountPathConflictError(f"an app is mounted under {path} already")
        if app is self:
            raise InvalidMountPathError("an app is not mounted under itself")
        self.mounted[path] = app
        self.version += 1
        try:
            yield
        finally:
            self.mounted.pop(path, None)
            self.version += 1

    def build(self) -> FastAPI:
        """Build a point-in-time ``FastAPI`` application from the current state.

        Subsequent mutations to this ``RestApp`` do not affect the returned
        snapshot, though each mounted sub-application continues to delegate
        dynamically to its own ``RestApp``.
        """
        app = app_over(self.identity, self.gate, self.services, self.routers, title=self.title, summary=self.summary, middleware=self.middleware)
        for path, mounted in self.mounted.items():
            app.mount(path, mounted.serving())
        return app

    def serving(self) -> DynamicAsgiApp:
        """Return the live :class:`DynamicAsgiApp` ASGI wrapper tracking this ``RestApp``."""
        return self._served


class RestConfig(PluginConfig):
    title: str = TITLE
    summary: str = SUMMARY
    """Application summary exposed in the OpenAPI document."""


class Rest(Plugin[RestConfig]):
    """Provides the deployment's ``RestApp`` with authentication routes.

    Also registers the runtime's gate nouns so that grants referencing unknown
    ``runtime.*`` nouns are rejected.
    """

    needs = (Identity, Gate)
    provides = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        gate = ctx.get(Gate)
        await ctx.enter(gate.own(OWNER, NOUNS))
        ctx.provide(RestApp, RestApp(ctx.get(Identity), gate, title=self.config.title, summary=self.config.summary))


class KnowledgeRoutes(Plugin):
    """Mounts knowledge-base and administration routes over ``KnowledgeService``."""

    needs = (KnowledgeService, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(KnowledgeService, ctx.get(KnowledgeService)))
        for router in KNOWLEDGE_ROUTERS:
            await ctx.enter(rest.include(router))


class RuntimeRoutes(Plugin):
    """Mounts runtime routes for turns, message submission, parked turns, and log consumers."""

    needs = (Runtime, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Runtime, ctx.get(Runtime)))
        await ctx.enter(rest.include(turns.router))
        await ctx.enter(rest.include(consumers.router))


class EventRoutes(Plugin):
    """Mounts the runtime log SSE stream (``GET /events``) and manages its background ``Feed``.

    Listens for ``AppClosing`` to stop the feed so open SSE streams terminate
    promptly during shutdown.

    Subclass hooks:
        * :meth:`feed`: Override to customize ``Feed`` construction.
    """

    needs = (Runtime, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest, feed = ctx.get(RestApp), self.feed(ctx.get(Runtime))
        await ctx.enter(rest.share(Feed, feed))
        await ctx.enter(rest.include(events.router))
        ctx.on(AppClosing, lambda closing: feed.stop())
        # Without a dedicated stop callback, the task is cancelled on shutdown and closes active readers.
        ctx.spawn(feed.run)

    def feed(self, runtime: Runtime) -> Feed:
        """Construct the ``Feed`` instance for ``runtime``."""
        return Feed(runtime)


class TrajectoryRoutes(Plugin):
    """Mounts agent trajectory endpoints (``GET /trajectories``, ``GET /trajectories/events``).

    Registers the ``trajectory.events`` gate noun and listens for
    ``AppClosing`` to terminate open trajectory SSE streams cleanly.
    """

    needs = (Recorder, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest, recorder = ctx.get(RestApp), ctx.get(Recorder)
        await ctx.enter(rest.gate.own(kept.OWNER, kept.NOUNS))
        await ctx.enter(rest.share(Recorder, recorder))
        await ctx.enter(rest.include(trajectories.router))
        ctx.on(AppClosing, lambda closing: recorder.stop())


class MountConfig(GroupConfig):
    path: str
    """Mount path prefix under the parent application (for example, ``/acme``)."""

    @field_validator("path")
    @classmethod
    def validate_path(cls, path: str) -> str:
        return mount_path(path)


class MountedGroup(GroupOf[MountConfig]):
    """Mounts a plugin group as an isolated sub-application under a parent path prefix.

    The parent entry specifies ``path``, while the nested group defines its own
    ``rest`` and route plugins without knowing where it is mounted. The same
    group file can therefore be mounted under multiple prefixes.

    Isolation is enabled by default (``isolate = True``), giving each mounted
    group its own ``RestApp``, ``Identity``, ``Runtime``, and other services
    separate from the parent and sibling groups unless overridden via explicit
    ``isolate`` configuration.
    """

    isolate = True

    def needed(self, root: Path) -> tuple[type, ...]:
        # Require the parent RestApp under which this group's sub-application is mounted.
        return tuple(dict.fromkeys((*super().needed(root), RestApp)))

    async def mount(self, ctx: Context) -> None:
        await super().mount(ctx)
        assert self.group is not None
        await ctx.enter(ctx.get(RestApp).mount(self.config.path, self.group.own(RestApp)))


class SessionConfig(PluginConfig):
    cookie: str = Field(default=COOKIE, min_length=1)
    """Session cookie name.

    Browsers scope cookies by host rather than port, so multiple deployments on
    the same host must configure distinct cookie names.
    """


class SessionRoutes(Plugin[SessionConfig]):
    """Enables cookie-based sessions for browser clients.

    Mounts ``POST /session`` and ``DELETE /session``, and shares ``Sessions`` so
    requests without an ``Authorization`` header authenticate via the session
    cookie.

    Subclass hooks:
        * :meth:`sessions`: Override to customize the ``Sessions`` instance.
    """

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Sessions, self.sessions()))
        await ctx.enter(rest.include(session.router))

    def sessions(self) -> Sessions:
        """Construct the ``Sessions`` instance for this deployment."""
        return Sessions(self.config.cookie)


class CorsConfig(PluginConfig):
    origins: list[str] = Field(min_length=1)
    """Allowed cross-origin browser frontends (``scheme://host[:port]``, e.g.
    ``http://localhost:5173``).

    Wildcard ``*`` is disallowed because credentialed cookie requests require
    explicit origins.
    """

    @field_validator("origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        return [origin(one) for one in origins]


class Cors(Plugin[CorsConfig]):
    """Enables CORS and trusted-origin cookie writes for configured browser frontends.

    Installs CORS middleware for preflight and credentialed responses, and
    shares ``Origins`` on app state so cookie-authenticated writes from those
    origins pass CSRF verification.

    Subclass hooks:
        * :meth:`middleware`: Override to customize the CORS middleware.
    """

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Origins, Origins(self.config.origins)))
        await ctx.enter(rest.wrap(self.middleware()))

    def middleware(self) -> Middleware:
        """Return Starlette's ``CORSMiddleware`` allowing credentials, all methods,
        and all headers for the configured origins."""
        return Middleware(CORSMiddleware, allow_origins=self.config.origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


class IdentityConfig(PluginConfig):
    directory: Path
    """Identity directory created by ``python -m tinderbox.identity create``.

    Relative paths are resolved against the deployment file's directory.
    """


class IdentityPlugin(Plugin[IdentityConfig]):
    """Provides a standalone ``Identity`` opened from a directory.

    Intended for deployments without a knowledge service, since
    ``KnowledgeService`` provides its own ``Identity``.
    """

    provides = (Identity,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(Identity, await ctx.enter(Identity.open(ctx.root / self.config.directory)))


class GateConfig(PluginConfig):
    directory: Path
    """Gate directory created by ``python -m tinderbox.gate create``.

    Relative paths are resolved against the deployment file's directory.
    """


class GatePlugin(Plugin[GateConfig]):
    """Provides a standalone ``Gate`` opened from a directory.

    Intended for deployments without a knowledge service, since
    ``KnowledgeService`` provides its own ``Gate``.
    """

    provides = (Gate,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(Gate, await ctx.enter(Gate.open(ctx.root / self.config.directory)))


class WebServerConfig(PluginConfig):
    host: str = "127.0.0.1"
    port: int = 8765
    """Port to bind. Port ``0`` selects an ephemeral free port, available via
    ``WebServer.port`` after startup."""


class WebServer(Plugin[WebServerConfig]):
    """Serves ``RestApp`` over HTTP using Uvicorn."""

    needs = (RestApp,)

    def __init__(self, config: WebServerConfig | None = None) -> None:
        super().__init__(config)
        self.server: uvicorn.Server | None = None
        self.rest: RestApp | None = None
        self.events: Events | None = None

    async def mount(self, ctx: Context) -> None:
        self.rest = rest = ctx.get(RestApp)
        self.events = ctx.events
        grace = ctx.grace
        ctx.spawn(lambda: self.serve(rest, grace), stop=self.stop)

    async def serve(self, rest: RestApp, grace: float) -> None:
        """Run Uvicorn against ``rest.serving()`` until :meth:`stop` is called.

        Args:
            rest: Application registry whose live ASGI wrapper is served.
            grace: Graceful shutdown timeout in seconds (passed to Uvicorn as
                ``timeout_graceful_shutdown`` so open connections cannot block
                shutdown indefinitely).
        """
        config = uvicorn.Config(rest.serving(), host=self.config.host, port=self.config.port, timeout_graceful_shutdown=math.ceil(grace))
        self.server = uvicorn.Server(config)
        await self.server.serve()

    def stop(self) -> None:
        """Initiate server shutdown.

        Emits ``AppClosing`` first so long-lived routes (such as SSE streams)
        close immediately instead of delaying graceful shutdown, then sets
        Uvicorn's ``should_exit`` flag.
        """
        if self.rest is not None and self.events is not None:
            self.events.emit(AppClosing(self.rest))
        if self.server is not None:
            self.server.should_exit = True

    @property
    def port(self) -> int:
        """Actual bound listening port, available after the server has started."""
        if self.server is None or not self.server.started:
            raise RuntimeError("the web server has not started")
        return self.server.servers[0].sockets[0].getsockname()[1]
