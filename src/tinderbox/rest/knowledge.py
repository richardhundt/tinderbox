"""Knowledge-base HTTP routes: entities, links, trigram search, and atomic batches.

Entity listings accept PostgREST query syntax so standard PostgREST clients can
query these endpoints directly::

    GET /entities/Order?price=gt.100&order=placed_on.desc&limit=10

Routes are ontology-agnostic rather than generated per entity type, and every
handler executes against a ``Knowledge`` view scoped to the caller's role.
"""

from typing import Annotated

from fastapi import APIRouter, Body, Query, Request
from pydantic import JsonValue

from tinderbox.knowledge import Change, Entity, Found, Link, Ontology, Ref, Unfit, parse_query_params
from tinderbox.rest.deps import Caller, Seen, Service

router = APIRouter(tags=["knowledge"])


@router.get("/scopes")
async def scopes(caller: Caller, service: Service) -> list[str]:
    """Return the scopes currently granted to the caller's role."""
    return [str(one) for one in await service.scopes(caller.role)]


@router.get("/ontology")
async def ontology(seen: Seen) -> Ontology:
    """Return the active ontology: entity types, properties, and link definitions."""
    return seen.ontology


@router.get("/entities/{type}")
async def find(type: str, request: Request, seen: Seen) -> list[Entity]:
    """Query entities of a given type using PostgREST syntax: property filters
    (`price=gt.100`), logical operators (`or`, `and`, `not`), `order`,
    `limit`, `offset`, and `select`."""
    return await seen.find(type, parse_query_params(dict(request.query_params)))


@router.get("/entities/{type}/{id:path}")
async def get(type: str, id: str, seen: Seen) -> Entity:
    """Fetch a single entity by type and ID. The `id` path parameter may contain `/`."""
    return await seen.get(type, id)


@router.put("/entities/{type}/{id:path}")
async def put(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Seen) -> Entity:
    """Create an entity or replace all of its properties. The entity's identity
    property is bound to the `id` in the path."""
    identity = seen.ontology.entity_type(type).identity.name
    if str(properties.get(identity, id)) != id:
        raise Unfit(f"the '{identity}' of the body is not the '{id}' of the path")
    made = await seen.put(type, {identity: id, **properties} if identity not in properties else properties)
    if made.id != id:
        raise Unfit(f"'{id}' is not a value of '{type}.{identity}'")
    return made


@router.patch("/entities/{type}/{id:path}")
async def patch(type: str, id: str, properties: Annotated[dict[str, JsonValue], Body()], seen: Seen) -> Entity:
    """Update a subset of properties on an existing entity; `null` removes a
    property. Returns the full entity, so read permission on the type is also
    required."""
    return await seen.patch(type, id, properties)


@router.delete("/entities/{type}/{id:path}", status_code=204)
async def delete(type: str, id: str, seen: Seen) -> None:
    """Delete an entity along with all incoming and outgoing links."""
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
    """List links filtered by link type and/or either endpoint. Each endpoint
    filter requires both type and ID (or neither)."""
    return await seen.links(source=_end("source", source_type, source_id), type=type, target=_end("target", target_type, target_id))


@router.put("/links", status_code=204)
async def link(given: Link, seen: Seen) -> None:
    """Create a link between two existing entities."""
    await seen.link(given.source, given.type, given.target)


@router.delete("/links", status_code=204)
async def unlink(given: Link, seen: Seen) -> None:
    """Delete an existing link."""
    await seen.unlink(given.source, given.type, given.target)


@router.get("/search")
async def search(
    seen: Seen,
    q: Annotated[str, Query(min_length=3, description="The text to look for; a part of a text, or one with a mistake in it.")],
    type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    least: Annotated[float, Query(ge=0, le=1, description="The share of the trigrams of `q` that a text has, at least.")] = 0.5,
) -> list[Found]:
    """Search readable entity types by trigram similarity against `q`, ranked
    by best match first."""
    return await seen.search(q, type=type, limit=limit, least=least)


@router.post("/batch", status_code=204)
async def batch(changes: list[Change], seen: Seen) -> None:
    """Apply all changes atomically in order; if any change fails, none are applied."""
    await seen.apply(changes)


def _end(which: str, type: str | None, id: str | None) -> Ref | None:
    if type is None and id is None:
        return None
    if type is None or id is None:
        raise Unfit(f"an end of a link is a type and an id: '{which}_type' and '{which}_id'")
    return Ref(type=type, id=id)
