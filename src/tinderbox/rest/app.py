"""The app: the routes, the errors, and the service behind them.

    app = create_app(lambda: KnowledgeService.open("deployment"))     # opens and closes the service
    app = app_over(service, routers=[mine])                           # a service that another owns

Nothing is put together at import.  Each request reaches the service
through FastAPI's dependencies.
"""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from starlette.types import Lifespan

from tinderbox.rest import admin, auth, errors, knowledge
from tinderbox.service import KnowledgeService

TITLE = "Tinderbox knowledge server"
SUMMARY = "A knowledge base for agents: entities and relationships held to an ontology, behind the scopes of a role."


def create_app(make: Callable[[], KnowledgeService], *, routers: Sequence[APIRouter] = ()) -> FastAPI:
    """An app over the service that *make* gives.  It is made when the app
    starts and closed when it ends.  *routers* are added after the app's
    own."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with make() as service:
            app.state.service = service
            yield

    return _assembled(FastAPI(title=TITLE, summary=SUMMARY, lifespan=lifespan), routers)


def app_over(service: KnowledgeService, *, routers: Sequence[APIRouter] = (), lifespan: Lifespan[FastAPI] | None = None) -> FastAPI:
    """An app over *service*, which is open and is another's to close: a
    plugin's, when a kernel mounted it."""
    app = _assembled(FastAPI(title=TITLE, summary=SUMMARY, lifespan=lifespan), routers)
    app.state.service = service
    return app


def _assembled(app: FastAPI, routers: Sequence[APIRouter]) -> FastAPI:
    errors.install(app)
    for router in (auth.router, knowledge.router, admin.router, *routers):
        app.include_router(router)
    return app
