"""FastAPI application factories wiring authentication, routers, and error handlers.

Examples::

    app = create_app(lambda: KnowledgeService.open("deployment"))
    app = app_over(identity, gate, {Runtime: runtime}, [turns.router])

No application is instantiated at import time. Route handlers resolve their
backing services through FastAPI dependencies (``deps``): ``Identity``
authenticates the caller, ``Gate`` resolves the caller's role scopes, and each
router delegates to its bound service instance.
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
"""Default routers exposed by a standalone knowledge server."""


def create_app(make: Callable[[], KnowledgeService], *, routers: Sequence[APIRouter] = ()) -> FastAPI:
    """Build a standalone FastAPI knowledge server managed by a lifespan context.

    The application calls ``make()`` on startup to open the
    ``KnowledgeService``, exposes its ``identity`` and ``gate`` on app state,
    and closes the service cleanly on shutdown.

    Args:
        make: Zero-argument factory returning a context-managed
            ``KnowledgeService`` instance.
        routers: Additional FastAPI routers mounted after
            ``KNOWLEDGE_ROUTERS``.

    Returns:
        A configured ``FastAPI`` application.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with make() as service:
            app.state.identity = service.identity
            app.state.gate = service.gate
            app.state.services = {KnowledgeService: service}
            yield

    return _attach_routers(FastAPI(title=KNOWLEDGE_TITLE, summary=KNOWLEDGE_SUMMARY, lifespan=lifespan), (*KNOWLEDGE_ROUTERS, *routers))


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
    """Build a FastAPI application over pre-opened services and caller-supplied routers.

    Services passed in ``services`` are assumed to be already open and remain
    owned by the caller (for example, a mounted plugin); the application does
    not close them on shutdown.

    Args:
        identity: Identity provider used for authentication and token claims.
        gate: Gate used to resolve the scopes held by a caller's role.
        services: Mapping from service type to live service instance for
            dependency injection.
        routers: Route groups to include after the built-in auth router.
        title: OpenAPI document title.
        summary: OpenAPI document summary.
        lifespan: Optional ASGI lifespan handler.
        middleware: Starlette middleware stack wrapping the app, with the
            first entry outermost.

    Returns:
        A configured ``FastAPI`` application.
    """
    app = _attach_routers(FastAPI(title=title, summary=summary, lifespan=lifespan, middleware=list(middleware)), routers)
    app.state.identity = identity
    app.state.gate = gate
    app.state.services = dict(services)
    return app


def _attach_routers(app: FastAPI, routers: Sequence[APIRouter]) -> FastAPI:
    errors.install(app)
    for router in (auth.router, *routers):
        app.include_router(router)
    return app
