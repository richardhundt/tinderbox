"""The app: the routes, the errors, and the service that its lifespan
opens and closes.

    app = create_app(lambda: KnowledgeService.open("deployment"))

Nothing is put together at import: the service is made when the app
starts, and each request reaches it through FastAPI's dependencies.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tinderbox.rest import admin, auth, errors, knowledge
from tinderbox.service import KnowledgeService


def create_app(make: Callable[[], KnowledgeService]) -> FastAPI:
    """An app over the service that *make* gives.  It is made when the app
    starts and closed when it ends."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with make() as service:
            app.state.service = service
            yield

    app = FastAPI(title="Tinderbox knowledge server", summary="A knowledge base for agents: entities and relationships held to an ontology, behind the scopes of a role.", lifespan=lifespan)
    errors.install(app)
    app.include_router(auth.router)
    app.include_router(knowledge.router)
    app.include_router(admin.router)
    return app
