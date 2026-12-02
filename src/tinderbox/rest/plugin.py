"""The HTTP surface as plugins.

    - id: rest
      name: rest
    - id: webserver
      name: webserver
      config:
        host: 127.0.0.1
        port: 8765

``Rest`` provides ``RestApp``, to which another plugin adds its routes.
``WebServer`` serves it with uvicorn, once every plugin is mounted, so
that the app it serves has the routes of each.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager

import uvicorn
from fastapi import APIRouter, FastAPI

from tinderbox.kernel import Context, Plugin, PluginConfig
from tinderbox.rest.app import app_over
from tinderbox.service import KnowledgeService


class RestApp:
    """The app of the knowledge service, to which routes are added.  The
    app is built when it is asked for, with the routes that are there
    then."""

    def __init__(self, service: KnowledgeService) -> None:
        self.service = service
        self.routers: list[APIRouter] = []

    @contextmanager
    def include(self, router: APIRouter) -> Iterator[None]:
        """Add *router* to the app, until the block is left.  A route is
        behind a token when it takes one of ``Seen``, ``Admin`` or
        ``Caller`` of ``tinderbox.rest.deps``."""
        self.routers.append(router)
        try:
            yield
        finally:
            self.routers.remove(router)

    def build(self) -> FastAPI:
        """The app, with its own routes and each router that was added."""
        return app_over(self.service, routers=self.routers)


class Rest(Plugin):
    """Provides the app of the knowledge service."""

    needs = (KnowledgeService,)
    provides = (RestApp,)

    async def mount(self, ctx: Context) -> None:
        ctx.provide(RestApp, RestApp(ctx.get(KnowledgeService)))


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

    async def mount(self, ctx: Context) -> None:
        rest, grace = ctx.get(RestApp), ctx.grace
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
        if self.server is not None:
            self.server.should_exit = True

    @property
    def port(self) -> int:
        """The port that is served, once the server has started."""
        if self.server is None or not self.server.started:
            raise RuntimeError("the web server has not started")
        return self.server.servers[0].sockets[0].getsockname()[1]
