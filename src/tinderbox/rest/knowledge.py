"""The knowledge base over HTTP: entities, links, the search and batches.

A client asks for a list of entities in PostgREST's syntax, so a client
of PostgREST can read from these routes:

    GET /entities/Order?price=gt.100&order=placed_on.desc&limit=10

The routes are the same for every ontology: this module does not make a
route for any one entity type.  Each route answers through the knowledge as
the caller's role may see it.
"""

from typing import Annotated

from fastapi import APIRouter, Body, Query, Request
from pydantic import JsonValue

from tinderbox.knowledge import Change, Entity, Found, Link, Ontology, Ref, Unfit, parse_query_params
from tinderbox.rest.deps import Caller, Seen, Service

router = APIRouter(tags=["knowledge"])


@router.get("/scopes")
async def scopes(caller: Caller, service: Service) -> list[str]:
    """Return the scopes of the caller's role, as they are now."""
    return [str(one) for one in await service.scopes(caller.role)]


@router.get("/ontology")
async def ontology(seen: Seen) -> Ontology:
    """Return the ontology: the entity types, their properties, and the
    relationships between them."""
    return seen.ontology


@router.get("/entities/{type}")
async def find(type: str, request: Request, seen: Seen) -> list[Entity]:
    """List the entities of a type, selected in PostgREST's syntax: a
    filter on a property (`price=gt.100`), `or`, `and`, `not`, `order`,
    `limit`, `offset` and `select`."""
    return await seen.find(type, parse_query_params(dict(request.query_params)))


@router.get("/entities/{type}/{id:path}")
async def get(type: str, id: str, seen: Seen) -> Entity:
    """Return one entity.  Its id is the rest of the path, and can contain
    a `/`."""
    return await seen.get(type, id)


@router.put("/entities/{type}/{id:path}")
async def put(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Seen) -> Entity:
    """Create the entity, or replace each of its properties.  The value of
    the entity's identity is the id in the path."""
    identity = seen.ontology.entity_type(type).identity.name
    if str(properties.get(identity, id)) != id:
        raise Unfit(f"the '{identity}' of the body is not the '{id}' of the path")
    made = await seen.put(type, {identity: id, **properties} if identity not in properties else properties)
    if made.id != id:
        raise Unfit(f"'{id}' is not a value of '{type}.{identity}'")
    return made


@router.patch("/entities/{type}/{id:path}")
async def patch(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Seen) -> Entity:
    """Set some properties of an entity that exists; `null` unsets a
    property.  The response holds the whole entity, so this route also
    requires the scope to read the type."""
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
    """List the links by their type and either end.  An end is a type and
    an id: give both or neither."""
    return await seen.links(source=_end("source", source_type, source_id), type=type, target=_end("target", target_type, target_id))


@router.put("/links", status_code=204)
async def link(given: Link, seen: Seen) -> None:
    """Link two entities that exist."""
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
    """Return the entities with a text that has enough of the trigrams of
    `q`, best first, from the types that the caller may read."""
    return await seen.search(q, type=type, limit=limit, least=least)


@router.post("/batch", status_code=204)
async def batch(changes: list[Change], seen: Seen) -> None:
    """Apply each change, in order, or none of them."""
    await seen.apply(changes)


def _end(which: str, type: str | None, id: str | None) -> Ref | None:
    if type is None and id is None:
        return None
    if type is None or id is None:
        raise Unfit(f"an end of a link is a type and an id: '{which}_type' and '{which}_id'")
    return Ref(type=type, id=id)
