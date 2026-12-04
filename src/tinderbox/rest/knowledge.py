"""The knowledge base over HTTP: entities, links, the search and batches.

A list of entities is asked for in PostgREST's syntax, so a client that
speaks it reads here:

    GET /entities/Order?price=gt.100&order=placed_on.desc&limit=10

The routes are the same for every ontology: none is made for a type.  Each
is answered by the knowledge as the caller's role may see it.
"""

from typing import Annotated

from fastapi import APIRouter, Body, Query, Request
from pydantic import JsonValue

from tinderbox.knowledge import Change, Entity, Found, Link, Ontology, Ref, Unfit, parse_query_params
from tinderbox.rest.deps import Caller, Seen, Service

router = APIRouter(tags=["knowledge"])


@router.get("/scopes")
async def scopes(caller: Caller, service: Service) -> list[str]:
    """The scopes of the caller's role, as they are now."""
    return [str(one) for one in await service.scopes(caller.role)]


@router.get("/ontology")
async def ontology(seen: Seen) -> Ontology:
    """The ontology: which entity types there are, their properties, and
    the relationships between them."""
    return seen.ontology


@router.get("/entities/{type}")
async def find(type: str, request: Request, seen: Seen) -> list[Entity]:
    """The entities of a type, asked for in PostgREST's syntax: a filter
    for a property (`price=gt.100`), `or`, `and`, `not`, `order`, `limit`,
    `offset` and `select`."""
    return await seen.find(type, parse_query_params(dict(request.query_params)))


@router.get("/entities/{type}/{id:path}")
async def get(type: str, id: str, seen: Seen) -> Entity:
    """One entity.  Its id is the rest of the path, and may have a `/`."""
    return await seen.get(type, id)


@router.put("/entities/{type}/{id:path}")
async def put(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Seen) -> Entity:
    """Make the entity, or replace each of its properties.  The identity
    is the one in the path."""
    identity = seen.ontology.entity_type(type).identity.name
    if str(properties.get(identity, id)) != id:
        raise Unfit(f"the '{identity}' of the body is not the '{id}' of the path")
    made = await seen.put(type, {identity: id, **properties} if identity not in properties else properties)
    if made.id != id:
        raise Unfit(f"'{id}' is not a value of '{type}.{identity}'")
    return made


@router.patch("/entities/{type}/{id:path}")
async def patch(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Seen) -> Entity:
    """Set some properties of an entity that is there; `null` unsets one.
    The whole entity comes back, so this takes the read as well."""
    return await seen.patch(type, id, properties)


@router.delete("/entities/{type}/{id:path}", status_code=204)
async def delete(type: str, id: str, seen: Seen) -> None:
    """Remove an entity, and each link from it and to it."""
    await seen.delete(type, id)


@router.get("/links")
async def links(
    seen: Seen,
    type: str | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> list[Link]:
    """The links by their type and either end.  An end is a type and an
    id, both or neither."""
    return await seen.links(source=_end("source", source_type, source_id), type=type, target=_end("target", target_type, target_id))


@router.put("/links", status_code=204)
async def link(given: Link, seen: Seen) -> None:
    """Join two entities that are there."""
    await seen.link(given.source, given.type, given.target)


@router.delete("/links", status_code=204)
async def unlink(given: Link, seen: Seen) -> None:
    """Remove a link."""
    await seen.unlink(given.source, given.type, given.target)


@router.get("/search")
async def search(
    seen: Seen,
    q: Annotated[str, Query(min_length=3, description="The text to look for; a part of a text, or one with a mistake in it.")],
    type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    least: Annotated[float, Query(ge=0, le=1, description="The share of the trigrams of `q` that a text has, at least.")] = 0.5,
) -> list[Found]:
    """The entities with a text that has enough of the trigrams of `q`,
    the best first; of the types that the caller may read."""
    return await seen.search(q, type=type, limit=limit, least=least)


@router.post("/batch", status_code=204)
async def batch(changes: list[Change], seen: Seen) -> None:
    """Each change, in order, or none of them."""
    await seen.apply(changes)


def _end(which: str, type: str | None, id: str | None) -> Ref | None:
    if type is None and id is None:
        return None
    if type is None or id is None:
        raise Unfit(f"an end of a link is a type and an id: '{which}_type' and '{which}_id'")
    return Ref(type=type, id=id)
