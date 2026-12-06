"""The app: sign-in, the routes that the caller passes to it, and the errors.

    app = create_app(lambda: KnowledgeService.open("deployment"))     # a knowledge server from a directory
    app = app_over(identity, gate, {Runtime: runtime}, [turns.router])    # what plugins put together

Nothing is built at import.  Each request reaches its service through
FastAPI's dependencies (``deps``).  Identity says who is asking, the gate
says which scopes the caller's role holds, and the routes of each service
run over the service object that was passed to the app for them.
"""

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from starlette.middleware import Middleware
from starlette.types import Lifespan

from tinderbox.gate import Gate
from tinderbox.identity import Identity
from tinderbox.rest import admin, auth, errors, knowledge
from tinderbox.service import KnowledgeService

TITLE = "Tinderbox"
SUMMARY = "Protocols, the agents and the people that take part in them, and what they know."

KNOWLEDGE_TITLE = "Tinderbox knowledge server"
KNOWLEDGE_SUMMARY = "A knowledge base for agents: entities and relationships held to an ontology, behind the scopes of a role."

KNOWLEDGE_ROUTERS = (knowledge.router, admin.router)
"""The routes over the knowledge service."""


def create_app(make: Callable[[], KnowledgeService], *, routers: Sequence[APIRouter] = ()) -> FastAPI:
    """Return a knowledge server: an app over the service that *make*
    returns, with that service's identity.  The app opens the service when
    it starts and closes it when it ends.  The app adds *routers* after its
    own routes."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with make() as service:
            app.state.identity = service.identity
            app.state.gate = service.gate
            app.state.services = {KnowledgeService: service}
            yield

    return _assembled(FastAPI(title=KNOWLEDGE_TITLE, summary=KNOWLEDGE_SUMMARY, lifespan=lifespan), (*KNOWLEDGE_ROUTERS, *routers))


def app_over(
    identity: Identity,
    gate: Gate,
    services: Mapping[type, object],
    routers: Sequence[APIRouter],
    *,
    title: str = TITLE,
    summary: str = SUMMARY,
    lifespan: Lifespan[FastAPI] | None = None,
    middleware: Sequence[Middleware] = (),
) -> FastAPI:
    """Return an app with sign-in by *identity*, the scopes of each role
    from *gate*, and the routes of *routers*.  Each router runs over the
    service in *services* that its dependencies ask for.  The services are
    already open when they are passed, and their owner closes them, not the
    app: a plugin is the owner when a kernel mounted it.  Each item of
    *middleware* wraps the app, the first one outermost."""
    app = _assembled(FastAPI(title=title, summary=summary, lifespan=lifespan, middleware=list(middleware)), routers)
    app.state.identity = identity
    app.state.gate = gate
    app.state.services = dict(services)
    return app


def _assembled(app: FastAPI, routers: Sequence[APIRouter]) -> FastAPI:
    errors.install(app)
    for router in (auth.router, *routers):
        app.include_router(router)
    return app
