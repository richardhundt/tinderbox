"""The HTTP surface as plugins.

    - id: rest
      name: rest                    # the app: signing in, and the gate that says what each role holds
    - id: turns
      name: runtime-routes          # the routes over the runtime
    - id: knowledge-routes
      name: knowledge-routes        # the routes over the knowledge service
    - id: events
      name: event-routes            # the runtime's log as a stream of server-sent events
    - id: trajectories
      name: trajectory-routes       # what the agents did in each turn, and a stream of it
    - id: session
      name: session                 # signing in to a cookie, for a page in a browser
    - id: cors
      name: cors                    # the pages of other origins that may call the app
      config:
        origins: ["http://localhost:5173"]
    - id: webserver
      name: webserver
      config:
        host: 127.0.0.1
        port: 8765
    - id: acme
      name: mount                   # a group of entries, whose own app is served under a path of this one
      config:
        path: /acme
        root: tenants/acme
        include: tenant.yml

``Rest`` provides ``RestApp``: the app with its sign-in.  Another plugin
adds its routes to the ``RestApp`` and shares the service that the routes
are over.  The plugins that a deployment names decide which routes it has.
``WebServer`` serves the app with uvicorn, as the app is at each request.
So a plugin that the kernel mounts or unmounts while the server runs adds
or removes its routes without a restart of the server.

Sign-in needs an ``Identity``, and the scopes of a caller's role come from
a ``Gate``.  The knowledge server provides both, from its directory.
``IdentityOf`` and ``GateOf`` each provide one from their own directory,
for a deployment without a knowledge server.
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
    """The app is about to stop being served.  The plugin that serves the
    app emits this event, with ``emit``, before it stops.  The event is for
    a route that holds a request open, such as a stream: the route's
    listener ends the request when the event arrives, so that the server
    does not wait for it."""

    app: RestApp


class NotAPath(ValueError):
    """The path under which an app is to be mounted does not have the form
    ``/acme`` or ``/clients/acme``."""


class PathTaken(ValueError):
    """An app is already mounted under that path."""


def mount_path(text: str) -> str:
    """Return *text* when it is a path that an app can be mounted under,
    and raise ``NotAPath`` otherwise.  Such a path begins with a slash,
    does not end with one, and does not have a part that is empty, ``.``
    or ``..``."""
    parts = text.split("/")[1:]
    if not text.startswith("/") or len(parts) == 0 or any(part in ("", ".", "..") for part in parts):
        raise NotAPath(f"an app is mounted under a path such as /acme, not under {text!r}")
    return text


class Served:
    """The app of a ``RestApp``, as an ASGI app that follows the
    ``RestApp``.  At each request, it is the app with the routes, services,
    middleware and mounted apps that the ``RestApp`` has at that moment.
    It builds the app again after a change, and a request that is already
    open stays with the app that received it."""

    def __init__(self, rest: RestApp) -> None:
        self.rest = rest
        self._app: FastAPI | None = None
        self._version = -1

    def app(self) -> FastAPI:
        """Return the app as the ``RestApp`` is now."""
        if self._app is None or self._version != self.rest.version:
            self._version, self._app = self.rest.version, self.rest.build()
        return self._app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app()(scope, receive, send)


class RestApp:
    """The app of a deployment, to which plugins add routes.

    ``build`` returns the app with what the ``RestApp`` holds at that
    moment.  ``serving`` returns an app that follows this one: a route, a
    shared service, a middleware or a mounted app that is added or removed
    later is present, or gone, at the next request.  A server serves the
    app that ``serving`` returns.

    Another app can be mounted under a path of this one (``mount``).  Its
    routes are then served under that path, with its own sign-in and
    whatever middleware wraps it.  The code that mounts the app chooses the
    path, and the mounted app does not know the path.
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
        """Each app that is mounted under a path of this one."""
        self.version = 0
        """Counts the changes to what the app holds.  ``Served`` builds the
        app again when this count differs from the version that it built."""
        self._served = Served(self)

    @contextmanager
    def include(self, router: APIRouter) -> Iterator[None]:
        """Add *router* to the app until the context exits.  A route
        requires a token when it takes a dependency from
        ``tinderbox.rest.deps``: ``Caller`` for who is asking, ``Seen`` and
        ``Admin`` over the knowledge service, and ``AsRole`` and
        ``AsOperator`` over the runtime."""
        self.routers.append(router)
        self.version += 1
        try:
            yield
        finally:
            self.routers.remove(router)
            self.version += 1

    @contextmanager
    def share[T](self, kind: type[T], service: T) -> Iterator[None]:
        """Make the app's routes use *service* where they ask for a *kind*,
        until the context exits.  The app holds only one service of each
        kind."""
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
        """Wrap the app in *middleware* until the context exits.  The
        middleware sees each request before any route, and each response
        after the route, including the response to an error.  The first
        middleware that is added is the outermost."""
        self.middleware.append(middleware)
        self.version += 1
        try:
            yield
        finally:
            self.middleware.remove(middleware)
            self.version += 1

    @contextmanager
    def mount(self, path: str, app: RestApp) -> Iterator[None]:
        """Serve *app* under *path* of this app until the context exits:
        ``/turns`` of *app* is then ``/acme/turns`` here.  Raise
        ``PathTaken`` when another app is mounted under *path*.  When this
        app has its own route for a path under *path*, a request for that
        path goes to this app's route, which is found first, and not to
        *app*."""
        path = mount_path(path)
        if path in self.mounted:
            raise PathTaken(f"an app is mounted under {path} already")
        if app is self:
            raise NotAPath("an app is not mounted under itself")
        self.mounted[path] = app
        self.version += 1
        try:
            yield
        finally:
            self.mounted.pop(path, None)
            self.version += 1

    def build(self) -> FastAPI:
        """Return the app as it is now, with its sign-in, each router that
        was added, each middleware around it, and each app that is mounted
        under one of its paths.  A change to this ``RestApp`` after the call
        does not reach the app that was built, but a mounted app follows
        its own ``RestApp``."""
        app = app_over(self.identity, self.gate, self.services, self.routers, title=self.title, summary=self.summary, middleware=self.middleware)
        for path, mounted in self.mounted.items():
            app.mount(path, mounted.serving())
        return app

    def serving(self) -> Served:
        """Return the app to pass to a server, which follows this
        ``RestApp``."""
        return self._served


class RestConfig(PluginConfig):
    title: str = TITLE
    summary: str = SUMMARY
    """What the app calls itself in its OpenAPI document."""


class Rest(Plugin[RestConfig]):
    """Provides the deployment's app, with sign-in and no other route.

    The app can carry the runtime, so this plugin tells the gate which
    nouns the runtime owns.  The gate then refuses a grant on any other
    ``runtime.`` noun.
    """

    needs = (Identity, Gate)
    provides = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        gate = ctx.get(Gate)
        await ctx.enter(gate.own(OWNER, NOUNS))
        ctx.provide(RestApp, RestApp(ctx.get(Identity), gate, title=self.config.title, summary=self.config.summary))


class KnowledgeRoutes(Plugin):
    """Adds the routes over the knowledge service to the app: the
    knowledge base as a role may read and write it, and the
    administration."""

    needs = (KnowledgeService, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(KnowledgeService, ctx.get(KnowledgeService)))
        for router in KNOWLEDGE_ROUTERS:
            await ctx.enter(rest.include(router))


class RuntimeRoutes(Plugin):
    """Adds the routes over the runtime to the app: a role's turns, a
    message sent as a role, and, for a role that holds the scopes, the
    parked turns and the consumers of the log."""

    needs = (Runtime, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Runtime, ctx.get(Runtime)))
        await ctx.enter(rest.include(turns.router))
        await ctx.enter(rest.include(consumers.router))


class EventRoutes(Plugin):
    """Adds the stream of the runtime's log to the app: ``GET /events``,
    as server-sent events.  The plugin makes the log's feed and runs it as
    the plugin's task.  When the app is about to stop being served, the
    plugin stops the feed, and each open stream ends.

    A subclass can override a step: ``feed`` makes the feed.
    """

    needs = (Runtime, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest, feed = ctx.get(RestApp), self.feed(ctx.get(Runtime))
        await ctx.enter(rest.share(Feed, feed))
        await ctx.enter(rest.include(events.router))
        ctx.on(AppClosing, lambda closing: feed.stop())
        # With no stop of its own, the task is cancelled when the deployment stops: its readers end with it.
        ctx.spawn(feed.run)

    def feed(self, runtime: Runtime) -> Feed:
        """Return the feed of this deployment's log."""
        return Feed(runtime)


class TrajectoryRoutes(Plugin):
    """Adds the agents' trajectories to the app: ``GET /trajectories``,
    the runs of one turn, and ``GET /trajectories/events``, every event as
    server-sent events.  The plugin registers the routes' noun,
    ``trajectory.events``, with the gate.  When the app is about to stop
    being served, the plugin ends each open stream."""

    needs = (Recorder, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest, recorder = ctx.get(RestApp), ctx.get(Recorder)
        await ctx.enter(rest.gate.own(kept.OWNER, kept.NOUNS))
        await ctx.enter(rest.share(Recorder, recorder))
        await ctx.enter(rest.include(trajectories.router))
        ctx.on(AppClosing, lambda closing: recorder.stop())


class MountConfig(GroupConfig):
    path: str
    """The path of the app above under which the group's app is served,
    for example ``/acme``."""

    @field_validator("path")
    @classmethod
    def is_a_path(cls, path: str) -> str:
        return mount_path(path)


class MountedGroup(GroupOf[MountConfig]):
    """Mounts its entries as a group, as ``group`` does, and serves the
    group's app under a path of the app above.

    This entry names the path.  The group's entries name their own
    ``rest`` and add their routes to it as any deployment does, and they
    do not know where they are served.  So one file of entries can be
    mounted under as many paths as there are entries that include it.

    The group is an app of its own, so every service that one of its
    plugins provides belongs to the group.  The group's app, sign-in and
    runtime are not those of the app above, and two such groups side by
    side each have their own.  An entry that names its realms itself, with
    ``isolate``, gets those realms instead of this isolation.
    """

    isolate = True

    def needed(self, root: Path) -> tuple[type, ...]:
        # The app above, under a path of which the app of the group is served.
        return tuple(dict.fromkeys((*super().needed(root), RestApp)))

    async def mount(self, ctx: Context) -> None:
        await super().mount(ctx)
        assert self.group is not None
        await ctx.enter(ctx.get(RestApp).mount(self.config.path, self.group.own(RestApp)))


class SessionConfig(PluginConfig):
    cookie: str = Field(default=COOKIE, min_length=1)
    """The name of the cookie.  A browser keeps cookies by host and not by
    port, so two deployments on one host must use two names."""


class SessionRoutes(Plugin[SessionConfig]):
    """Adds a session for a page in a browser to the app: ``POST /session``
    signs in to a cookie, ``DELETE /session`` makes the browser drop the
    cookie, and the cookie signs a request that does not have an
    ``Authorization`` header.

    A subclass can override a step: ``sessions`` makes the object that
    reads and writes the cookie.
    """

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Sessions, self.sessions()))
        await ctx.enter(rest.include(session.router))

    def sessions(self) -> Sessions:
        """Return this deployment's sessions."""
        return Sessions(self.config.cookie)


class CorsConfig(PluginConfig):
    origins: list[str] = Field(min_length=1)
    """Each origin whose pages may call the app: a scheme, a host and a
    port, such as ``http://localhost:5173``.  A ``*`` is not allowed,
    because the app accepts a cookie, and a cookie is not for every site."""

    @field_validator("origins")
    @classmethod
    def each_is_an_origin(cls, origins: list[str]) -> list[str]:
        return [origin(one) for one in origins]


class Cors(Plugin[CorsConfig]):
    """Lets the pages of the origins in its settings call the app from a
    browser.  The middleware answers the browser's preflight request, and
    each response says that the page may read it, with a session's cookie.
    The app also accepts a write by cookie from these origins.

    A subclass can override a step: ``middleware`` makes the middleware
    that wraps the app.
    """

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Origins, Origins(self.config.origins)))
        await ctx.enter(rest.wrap(self.middleware()))

    def middleware(self) -> Middleware:
        """Return Starlette's own CORS middleware for the origins in the
        settings: any method, any header, and the cookie."""
        return Middleware(CORSMiddleware, allow_origins=self.config.origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


class IdentityConfig(PluginConfig):
    directory: Path
    """The identity's directory, which `python -m tinderbox.identity
    create` made.  A relative path is resolved against the directory of the
    deployment file."""


class IdentityOf(Plugin[IdentityConfig]):
    """Provides the identity of a directory: the principals, and the
    secret that signs their tokens.  It is for a deployment without a
    knowledge server, because a knowledge server provides its own
    identity."""

    provides = (Identity,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(Identity, await ctx.enter(Identity.open(ctx.root / self.config.directory)))


class GateConfig(PluginConfig):
    directory: Path
    """The gate's directory, which `python -m tinderbox.gate create`
    made.  A relative path is resolved against the directory of the
    deployment file."""


class GateOf(Plugin[GateConfig]):
    """Provides the gate of a directory: the scopes of each role.  It is
    for a deployment without a knowledge server, because a knowledge server
    provides its own gate."""

    provides = (Gate,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(Gate, await ctx.enter(Gate.open(ctx.root / self.config.directory)))


class WebServerConfig(PluginConfig):
    host: str = "127.0.0.1"
    port: int = 8765
    """Port 0 takes a free port, and ``WebServer.port`` returns the port
    that it took."""


class WebServer(Plugin[WebServerConfig]):
    """Serves the app over HTTP, with uvicorn."""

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
        """Serve the app until ``stop``, as the app is at each request.
        After ``stop``, a request that is still open has *grace* seconds,
        the grace period that the kernel gives this task, because uvicorn
        would otherwise wait for the request for ever."""
        config = uvicorn.Config(rest.serving(), host=self.config.host, port=self.config.port, timeout_graceful_shutdown=math.ceil(grace))
        self.server = uvicorn.Server(config)
        await self.server.serve()

    def stop(self) -> None:
        """Make the server exit.  This method first emits ``AppClosing``
        for the app, so that an open stream ends now and the server does not
        wait for it."""
        if self.rest is not None and self.events is not None:
            self.events.emit(AppClosing(self.rest))
        if self.server is not None:
            self.server.should_exit = True

    @property
    def port(self) -> int:
        """The port that the server listens on, once it has started."""
        if self.server is None or not self.server.started:
            raise RuntimeError("the web server has not started")
        return self.server.servers[0].sockets[0].getsockname()[1]
