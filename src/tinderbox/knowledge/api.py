"""A knowledge base over HTTP.

    app = create_app(view)

``view`` is the deployment's: a request in, the knowledge that this caller
gets out.  That is where a caller is told from another, and where a gate
is put in front: this module knows neither.  There is no default.

A list of entities is asked for in PostgREST's syntax, so a client that
speaks it reads here:

    GET /entities/Order?price=gt.100&order=placed_on.desc&limit=10

The routes are the same for every ontology: none is made for a type.
"""

# No ``from __future__ import annotations`` here: FastAPI reads the
# annotations of a route as they are.

import inspect
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import JsonValue

from tinderbox.knowledge.base import Knowledge
from tinderbox.knowledge.model import Change, Entity, Found, Link, NotFound, Ref
from tinderbox.knowledge.ontology import Ontology, Unfit
from tinderbox.knowledge.query import QueryParseError, QueryValidationError, parse_query_params

View = Callable[[Request], Awaitable[Knowledge] | Knowledge]
"""A request in, the knowledge that its caller gets out.  It raises
``PermissionError`` for a caller that gets none."""


def create_app(view: View) -> FastAPI:
    """The app.  Each request is answered by the knowledge that *view*
    gives for it."""
    app = FastAPI(title="Tinderbox knowledge base")

    async def knowledge(request: Request) -> Any:
        found = view(request)
        return await found if inspect.isawaitable(found) else found

    def refused(status: int) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
        async def answer(request: Request, error: Exception) -> JSONResponse:
            return JSONResponse({"error": type(error).__name__, "why": str(error)}, status_code=status)

        return answer

    app.add_exception_handler(NotFound, refused(404))
    app.add_exception_handler(PermissionError, refused(403))
    app.add_exception_handler(Unfit, refused(422))
    app.add_exception_handler(QueryParseError, refused(400))
    app.add_exception_handler(QueryValidationError, refused(400))

    @app.get("/ontology")
    async def ontology(seen: Any = Depends(knowledge)) -> Ontology:
        return seen.ontology

    @app.get("/entities/{type}")
    async def find(type: str, request: Request, seen: Any = Depends(knowledge)) -> list[Entity]:
        return await seen.find(type, parse_query_params(dict(request.query_params)))

    @app.get("/entities/{type}/{id}")
    async def get(type: str, id: str, seen: Any = Depends(knowledge)) -> Entity:
        return await seen.get(type, id)

    @app.put("/entities/{type}/{id}")
    async def put(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Any = Depends(knowledge)) -> Entity:
        """Make the entity, or replace each of its properties.  The
        identity is the one in the path."""
        identity = seen.ontology.entity_type(type).identity.name
        if str(properties.get(identity, id)) != id:
            raise Unfit(f"the '{identity}' of the body is not the '{id}' of the path")
        made = await seen.put(type, {identity: id, **properties} if identity not in properties else properties)
        if made.id != id:
            raise Unfit(f"'{id}' is not a value of '{type}.{identity}'")
        return made

    @app.patch("/entities/{type}/{id}")
    async def patch(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Any = Depends(knowledge)) -> Entity:
        return await seen.patch(type, id, properties)

    @app.delete("/entities/{type}/{id}", status_code=204)
    async def delete(type: str, id: str, seen: Any = Depends(knowledge)) -> None:
        await seen.delete(type, id)

    @app.get("/links")
    async def links(
        type: str | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        seen: Any = Depends(knowledge),
    ) -> list[Link]:
        return await seen.links(source=_end("source", source_type, source_id), type=type, target=_end("target", target_type, target_id))

    @app.put("/links", status_code=204)
    async def link(given: Link, seen: Any = Depends(knowledge)) -> None:
        await seen.link(given.source, given.type, given.target)

    @app.delete("/links", status_code=204)
    async def unlink(given: Link, seen: Any = Depends(knowledge)) -> None:
        await seen.unlink(given.source, given.type, given.target)

    @app.get("/search")
    async def search(
        q: Annotated[str, Query(min_length=3)],
        type: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        least: Annotated[float, Query(ge=0, le=1)] = 0.5,
        seen: Any = Depends(knowledge),
    ) -> list[Found]:
        return await seen.search(q, type=type, limit=limit, least=least)

    @app.post("/batch", status_code=204)
    async def batch(changes: list[Change], seen: Any = Depends(knowledge)) -> None:
        """Each change, in order, or none of them."""
        await seen.apply(changes)

    return app


def _end(which: str, type: str | None, id: str | None) -> Ref | None:
    if type is None and id is None:
        return None
    if type is None or id is None:
        raise Unfit(f"an end of a link is a type and an id: '{which}_type' and '{which}_id'")
    return Ref(type=type, id=id)
