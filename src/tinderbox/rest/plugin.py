"""The HTTP surface as plugins.

    - id: rest
      name: rest                    # the app, and signing in
    - id: turns
      name: runtime-routes          # the routes over the runtime
    - id: knowledge-routes
      name: knowledge-routes        # the routes over the knowledge service
    - id: events
      name: event-routes            # the runtime's log as a stream of server-sent events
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

Signing in needs an ``Identity``.  The knowledge server provides the one
of its directory; ``IdentityOf`` provides one from a directory of its
own, for a deployment with no knowledge server.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi import APIRouter, FastAPI

from tinderbox.identity import Identity
from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.rest import consumers, events, turns
from tinderbox.rest.app import KNOWLEDGE_ROUTERS, SUMMARY, TITLE, app_over
from tinderbox.runtime import Feed, Runtime
from tinderbox.service import KnowledgeService


class RestApp:
    """The app of a deployment, to which routes are added.  The app is
    built when it is asked for, with the routes that are there then."""

    def __init__(self, identity: Identity, *, title: str = TITLE, summary: str = SUMMARY) -> None:
        self.identity = identity
        self.title = title
        self.summary = summary
        self.routers: list[APIRouter] = []
        self.services: dict[type, object] = {}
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
        """The app, with its sign-in and each router that was added."""
        return app_over(self.identity, self.services, self.routers, title=self.title, summary=self.summary)


class RestConfig(PluginConfig):
    title: str = TITLE
    summary: str = SUMMARY
    """What the app calls itself in its OpenAPI document."""


class Rest(Plugin[RestConfig]):
    """Provides the app of the deployment: sign-in, and no other route."""

    needs = (Identity,)
    provides = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(RestApp, RestApp(ctx.get(Identity), title=self.config.title, summary=self.config.summary))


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
    message sent as a role, and for an operator the parked turns and the
    consumers of the log."""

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
