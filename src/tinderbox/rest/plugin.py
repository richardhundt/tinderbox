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

``Rest`` provides ``RestApp``: the app with its sign-in, to which another
plugin adds its routes and shares the service that they are over.  Which
routes a deployment has is which plugins it names.  ``WebServer`` serves
the app with uvicorn, once every plugin is mounted, so that it has the
routes of each.

Signing in needs an ``Identity``, and what a caller's role holds is asked
of a ``Gate``.  The knowledge server provides the two of its directory;
``IdentityOf`` and ``GateOf`` each provide one from a directory of its
own, for a deployment with no knowledge server.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi import APIRouter, FastAPI
from pydantic import Field, field_validator
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware

from tinderbox.gate import Gate
from tinderbox.identity import Identity
from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.rest import consumers, events, session, trajectories, turns
from tinderbox.rest.app import KNOWLEDGE_ROUTERS, SUMMARY, TITLE, app_over
from tinderbox.rest.browser import COOKIE, Origins, Sessions, origin
from tinderbox.runtime import NOUNS, OWNER, Feed, Recorder, Runtime
from tinderbox.runtime import trajectory as kept
from tinderbox.service import KnowledgeService


class RestApp:
    """The app of a deployment, to which routes are added.  The app is
    built when it is asked for, with the routes that are there then."""

    def __init__(self, identity: Identity, gate: Gate, *, title: str = TITLE, summary: str = SUMMARY) -> None:
        self.identity = identity
        self.gate = gate
        self.title = title
        self.summary = summary
        self.routers: list[APIRouter] = []
        self.services: dict[type, object] = {}
        self.middleware: list[Middleware] = []
        self._closing: list[Callable[[], object]] = []

    @contextmanager
    def include(self, router: APIRouter) -> Iterator[None]:
        """Add *router* to the app, until the block is left.  A route is
        behind a token when it takes a dependency of ``tinderbox.rest.deps``:
        ``Caller`` for who is asking, ``Seen`` and ``Admin`` over the
        knowledge service, ``AsRole`` and ``AsOperator`` over the runtime."""
        self.routers.append(router)
        try:
            yield
        finally:
            self.routers.remove(router)

    @contextmanager
    def share[T](self, kind: type[T], service: T) -> Iterator[None]:
        """Have the routes of the app be over *service* where they ask for
        a *kind*, until the block is left.  One service of a kind."""
        if kind in self.services:
            raise ValueError(f"the app has a {kind.__name__} already")
        self.services[kind] = service
        try:
            yield
        finally:
            self.services.pop(kind, None)

    @contextmanager
    def wrap(self, middleware: Middleware) -> Iterator[None]:
        """Put *middleware* around the app, until the block is left.  It
        has each request before any route and each answer after, the
        answer to an error too.  The first that is put is the outermost."""
        self.middleware.append(middleware)
        try:
            yield
        finally:
            self.middleware.remove(middleware)

    @contextmanager
    def closing(self, call: Callable[[], object]) -> Iterator[None]:
        """Have *call* called when the app is about to stop being served,
        until the block is left.  It is for a route that holds a request
        open, a stream: it ends the request then, so that the server
        does not wait for it."""
        self._closing.append(call)
        try:
            yield
        finally:
            self._closing.remove(call)

    def close(self) -> None:
        """Say that the app is about to stop being served: each function
        of ``closing`` is called.  Whoever serves the app calls this
        before it stops."""
        for call in list(self._closing):
            call()

    def build(self) -> FastAPI:
        """The app, with its sign-in, each router that was added, and each
        middleware around it."""
        return app_over(self.identity, self.gate, self.services, self.routers, title=self.title, summary=self.summary, middleware=self.middleware)


class RestConfig(PluginConfig):
    title: str = TITLE
    summary: str = SUMMARY
    """What the app calls itself in its OpenAPI document."""


class Rest(Plugin[RestConfig]):
    """Provides the app of the deployment: sign-in, and no other route.

    The app can carry the runtime, so the gate is told here which nouns
    are the runtime's own: a grant on another is then refused.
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
    message sent as a role, and for who holds the scopes the parked turns
    and the consumers of the log."""

    needs = (Runtime, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Runtime, ctx.get(Runtime)))
        await ctx.enter(rest.include(turns.router))
        await ctx.enter(rest.include(consumers.router))


class EventRoutes(Plugin):
    """Adds the stream of the runtime's log to the app: ``GET /events``,
    as server-sent events.  It makes the feed of the log and runs it as
    its task; the feed is stopped, and each open stream ended, when the
    app is about to stop being served.

    A subclass can change a step: ``feed`` makes the feed.
    """

    needs = (Runtime, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest, feed = ctx.get(RestApp), self.feed(ctx.get(Runtime))
        await ctx.enter(rest.share(Feed, feed))
        await ctx.enter(rest.include(events.router))
        await ctx.enter(rest.closing(feed.stop))
        # With no stop of its own, the task is cancelled when the deployment stops: its readers end with it.
        ctx.spawn(feed.run)

    def feed(self, runtime: Runtime) -> Feed:
        """The feed of this deployment's log."""
        return Feed(runtime)


class TrajectoryRoutes(Plugin):
    """Adds what the agents did to the app: ``GET /trajectories``, the
    runs of one turn, and ``GET /trajectories/events``, every event as
    server-sent events.  It tells the gate of the noun that the routes
    take, ``trajectory.events``, and each open stream is ended when the
    app is about to stop being served."""

    needs = (Recorder, RestApp)

    async def mount(self, ctx: Context) -> None:
        rest, recorder = ctx.get(RestApp), ctx.get(Recorder)
        await ctx.enter(rest.gate.own(kept.OWNER, kept.NOUNS))
        await ctx.enter(rest.share(Recorder, recorder))
        await ctx.enter(rest.include(trajectories.router))
        await ctx.enter(rest.closing(recorder.stop))


class SessionConfig(PluginConfig):
    cookie: str = Field(default=COOKIE, min_length=1)
    """The name of the cookie.  A browser keeps cookies by host and not by
    port: two deployments on one host take two names."""


class SessionRoutes(Plugin[SessionConfig]):
    """Adds a session for a page in a browser to the app: ``POST /session``
    signs in to a cookie, ``DELETE /session`` drops it, and a request with
    no ``Authorization`` header is signed by the cookie.

    A subclass can change a step: ``sessions`` makes what reads and
    writes the cookie.
    """

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Sessions, self.sessions()))
        await ctx.enter(rest.include(session.router))

    def sessions(self) -> Sessions:
        """The sessions of this deployment."""
        return Sessions(self.config.cookie)


class CorsConfig(PluginConfig):
    origins: list[str] = Field(min_length=1)
    """Each origin whose pages may call the app: a scheme, a host and a
    port, as ``http://localhost:5173``.  There is no ``*``: the app takes
    a cookie, and a cookie is not for every site."""

    @field_validator("origins")
    @classmethod
    def each_is_an_origin(cls, origins: list[str]) -> list[str]:
        return [origin(one) for one in origins]


class Cors(Plugin[CorsConfig]):
    """Lets the pages of the origins of its settings call the app from a
    browser: the browser's question before a request is answered, and each
    answer says that the page may read it, with the cookie of a session.
    Those origins are also the ones from which a write by cookie is taken.

    A subclass can change a step: ``middleware`` makes what is put around
    the app.
    """

    needs = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        rest = ctx.get(RestApp)
        await ctx.enter(rest.share(Origins, Origins(self.config.origins)))
        await ctx.enter(rest.wrap(self.middleware()))

    def middleware(self) -> Middleware:
        """Starlette's own, for the origins of the settings: any method
        and any header, and the cookie."""
        return Middleware(CORSMiddleware, allow_origins=self.config.origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


class IdentityConfig(PluginConfig):
    directory: Path
    """The directory of the identity, which `python -m tinderbox.identity
    create` made.  A path that does not start at the root is taken from
    the directory of the deployment file."""


class IdentityOf(Plugin[IdentityConfig]):
    """Provides the identity of a directory: the principals, and the
    secret that signs their tokens.  For a deployment with no knowledge
    server, which provides its own."""

    provides = (Identity,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(Identity, await ctx.enter(Identity.open(ctx.root / self.config.directory)))


class GateConfig(PluginConfig):
    directory: Path
    """The directory of the gate, which `python -m tinderbox.gate create`
    made.  A path that does not start at the root is taken from the
    directory of the deployment file."""


class GateOf(Plugin[GateConfig]):
    """Provides the gate of a directory: the scopes of each role.  For a
    deployment with no knowledge server, which provides its own."""

    provides = (Gate,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(Gate, await ctx.enter(Gate.open(ctx.root / self.config.directory)))


class WebServerConfig(PluginConfig):
    host: str = "127.0.0.1"
    port: int = 8765
    """0 takes a port that is free; ``WebServer.port`` says which."""


class WebServer(Plugin[WebServerConfig]):
    """Serves the app over HTTP, with uvicorn."""

    needs = (RestApp,)

    def __init__(self, config: WebServerConfig | None = None) -> None:
        super().__init__(config)
        self.server: uvicorn.Server | None = None
        self.rest: RestApp | None = None

    async def mount(self, ctx: Context) -> None:
        self.rest = rest = ctx.get(RestApp)
        grace = ctx.grace
        ctx.spawn(lambda: self.serve(rest, grace), stop=self.stop)

    async def serve(self, rest: RestApp, grace: float) -> None:
        """Build the app, which by now has each plugin's routes, and serve
        it until ``stop``.  When it is stopped, a request that is still
        open has *grace* seconds, as the kernel gives this task: uvicorn
        would otherwise wait for it for ever."""
        config = uvicorn.Config(rest.build(), host=self.config.host, port=self.config.port, timeout_graceful_shutdown=math.ceil(grace))
        self.server = uvicorn.Server(config)
        await self.server.serve()

    def stop(self) -> None:
        """Have the server end.  The app is told first, so that a stream
        which is open ends now and is not waited for."""
        if self.rest is not None:
            self.rest.close()
        if self.server is not None:
            self.server.should_exit = True

    @property
    def port(self) -> int:
        """The port that is served, once the server has started."""
        if self.server is None or not self.server.started:
            raise RuntimeError("the web server has not started")
        return self.server.servers[0].sockets[0].getsockname()[1]
