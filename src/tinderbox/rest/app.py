"""The app: signing in, the routes that it is given, and the errors.

    app = create_app(lambda: KnowledgeService.open("deployment"))     # a knowledge server from a directory
    app = app_over(identity, gate, {Runtime: runtime}, [turns.router])    # what plugins put together

Nothing is put together at import.  Each request reaches its service
through FastAPI's dependencies (``deps``): who is asking is identity's to
say, what its role holds is the gate's, and the routes of each service are
over the service that the app was given for them.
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
    """A knowledge server: an app over the service that *make* gives, with
    the identity of that service.  The service is made when the app starts
    and closed when it ends.  *routers* are added after the app's own."""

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
    """An app with sign-in by *identity*, the scopes of each role from
    *gate*, and the routes of *routers*, each over the service of
    *services* that it asks for.  What it is over is
    open, and another's to close: a plugin's, when a kernel mounted it.
    Each of *middleware* is around the app, the first outermost."""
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
