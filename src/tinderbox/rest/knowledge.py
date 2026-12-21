"""Knowledge-base HTTP routes: entities, links, trigram search, and atomic batches.

Entity listings accept PostgREST query syntax so standard PostgREST clients can
query these endpoints directly::

    GET /entities/Order?price=gt.100&order=placed_on.desc&limit=10

Routes are ontology-agnostic rather than generated per entity type, and every
handler executes against a ``Knowledge`` view scoped to the caller's role.
"""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Body, Query, Request
from pydantic import BaseModel, Field, JsonValue

from tinderbox.knowledge import (
    AuthorityTier,
    Change,
    Entity,
    EntityVersion,
    Grounding,
    Link,
    Ontology,
    ReachableHit,
    RecordStatus,
    Ref,
    SchemaViolationError,
    SearchHit,
    parse_query_params,
)
from tinderbox.rest.deps import Caller, ScopedKnowledge, Service

router = APIRouter(tags=["knowledge"])


@router.get("/scopes")
async def scopes(caller: Caller, service: Service) -> list[str]:
    """Return the scopes currently granted to the caller's role."""
    return [str(one) for one in await service.scopes_for(caller.roles)]


@router.get("/ontology")
async def ontology(knowledge: ScopedKnowledge) -> Ontology:
    """Return the active ontology: entity types, properties, and link definitions."""
    return knowledge.ontology


@router.get("/entity-scopes")
async def entity_scopes(knowledge: ScopedKnowledge, type: str | None = None) -> list[str]:
    """Return sorted distinct knowledge-graph scopes populated by readable entities."""
    return await knowledge.list_scopes(type=type)


@router.get("/entities/{type}")
async def find(type: str, request: Request, knowledge: ScopedKnowledge) -> list[Entity]:
    """Query entities of a given type using PostgREST syntax: property filters
    (`price=gt.100`), logical operators (`or`, `and`, `not`), `order`,
    `limit`, `offset`, `select`, and repeated `scopes` filters (`scopes=global&scopes=project:flint`)."""
    raw_scopes = request.query_params.getlist("scopes")
    params = {k: v for k, v in request.query_params.items() if k != "scopes"}
    return await knowledge.find(type, parse_query_params(params), scopes=raw_scopes or None)


@router.get("/entities/{type}/{id:path}")
async def get(type: str, id: str, knowledge: ScopedKnowledge) -> Entity:
    """Fetch a single entity by type and ID. The `id` path parameter may contain `/`."""
    return await knowledge.get(type, id)


@router.put("/entities/{type}/{id:path}")
async def put(
    type: str,
    id: str,
    properties: Annotated[dict[str, JsonValue], Body()],
    knowledge: ScopedKnowledge,
    scope: str | None = None,
) -> Entity:
    """Create an entity or replace all of its properties. The entity's identity
    property is bound to the `id` in the path."""
    identity = knowledge.ontology.entity_type(type).identity.name
    if str(properties.get(identity, id)) != id:
        raise SchemaViolationError(f"the '{identity}' of the body is not the '{id}' of the path")
    made = await knowledge.put(type, {identity: id, **properties} if identity not in properties else properties, scope=scope)
    if made.id != id:
        raise SchemaViolationError(f"'{id}' is not a value of '{type}.{identity}'")
    return made


@router.patch("/entities/{type}/{id:path}")
async def patch(
    type: str,
    id: str,
    properties: Annotated[dict[str, JsonValue], Body()],
    knowledge: ScopedKnowledge,
    scope: str | None = None,
) -> Entity:
    """Update a subset of properties on an existing entity; `null` removes a
    property. Returns the full entity, so read permission on the type is also
    required."""
    return await knowledge.patch(type, id, properties, scope=scope)


@router.delete("/entities/{type}/{id:path}", status_code=204)
async def delete(type: str, id: str, knowledge: ScopedKnowledge) -> None:
    """Delete an entity along with all incoming and outgoing links."""
    await knowledge.delete(type, id)


@router.get("/links")
async def links(
    knowledge: ScopedKnowledge,
    type: str | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> list[Link]:
    """List links filtered by link type and/or either endpoint. Each endpoint
    filter requires both type and ID (or neither)."""
    return await knowledge.links(source=_end("source", source_type, source_id), type=type, target=_end("target", target_type, target_id))


@router.put("/links", status_code=204)
async def link(body: Link, knowledge: ScopedKnowledge) -> None:
    """Create a link between two existing entities."""
    await knowledge.link(body.source, body.type, body.target)


@router.delete("/links", status_code=204)
async def unlink(body: Link, knowledge: ScopedKnowledge) -> None:
    """Delete an existing link."""
    await knowledge.unlink(body.source, body.type, body.target)


@router.get("/reachable/{type}/{id:path}")
async def reachable(
    type: str,
    id: str,
    knowledge: ScopedKnowledge,
    types: Annotated[list[str] | None, Query(description="Restrict traversal to one or more relationship types.")] = None,
    incoming: bool = False,
    max_depth: Annotated[int | None, Query(ge=1, description="Maximum hop distance to traverse.")] = None,
    scopes: Annotated[list[str] | None, Query(description="Restrict traversal and results to one or more knowledge-graph scopes.")] = None,
) -> list[ReachableHit]:
    """Return readable entities reachable from `(type, id)` across one or more links."""
    return await knowledge.reachable(
        Ref(type=type, id=id),
        types,
        incoming=incoming,
        max_depth=max_depth,
        scopes=scopes,
    )


@router.get("/search")
async def search(
    knowledge: ScopedKnowledge,
    q: Annotated[str, Query(min_length=3, description="The text to look for; a part of a text, or one with a mistake in it.")],
    type: str | None = None,
    scopes: Annotated[list[str] | None, Query(description="Restrict results to one or more knowledge-graph scopes.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    least: Annotated[float, Query(ge=0, le=1, description="The share of the trigrams of `q` that a text has, at least.")] = 0.5,
) -> list[SearchHit]:
    """Search readable entity types by trigram similarity against `q`, ranked
    by best match first."""
    return await knowledge.search(q, type=type, scopes=scopes, limit=limit, min_score=least)


@router.post("/batch", status_code=204)
async def batch(changes: list[Change], knowledge: ScopedKnowledge) -> None:
    """Apply all changes atomically in order; if any change fails, none are applied."""
    await knowledge.apply(changes)


class PromoteBody(BaseModel):
    """Request body for ``POST /medallion/{type}/{id}/promote``."""

    target_tier: AuthorityTier
    grounding: Grounding | str | None = None
    ttl_days: int | None = Field(default=30, ge=1, le=3650)
    valid_to: str | None = None


class RevokeBody(BaseModel):
    """Request body for ``POST /medallion/{type}/{id}/revoke``."""

    reason: str | None = None
    superseded_by: str | None = None
    valid_to: str | None = None


@router.get("/history/{type}/{id:path}")
async def history(type: str, id: str, knowledge: ScopedKnowledge) -> list[EntityVersion]:
    """Return the full append-only bi-temporal version history of one entity."""
    return await knowledge.history(type, id)


@router.get("/at/{type}/{id:path}")
async def at(
    type: str,
    id: str,
    knowledge: ScopedKnowledge,
    valid_at: str | None = None,
    recorded_at: str | None = None,
) -> EntityVersion:
    """Return the bi-temporal version of an entity effective at `(valid_at, recorded_at)`."""
    return await knowledge.at(type, id, valid_at=valid_at, recorded_at=recorded_at)


@router.get("/versions/{type}")
async def versions(
    type: str,
    knowledge: ScopedKnowledge,
    tier: AuthorityTier | None = None,
    min_tier: AuthorityTier | None = None,
    status: RecordStatus | None = None,
    scopes: Annotated[list[str] | None, Query(description="Restrict versions to one or more knowledge-graph scopes.")] = None,
    valid_at: str | None = None,
    recorded_at: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[EntityVersion]:
    """Query entity versions of a type filtered by medallion tier, status, scope, and bi-temporal point."""
    return await knowledge.find_versions(
        type,
        tier=tier,
        min_tier=min_tier,
        status=status,
        scopes=scopes,
        valid_at=valid_at,
        recorded_at=recorded_at,
        limit=limit,
        offset=offset,
    )


@router.post("/medallion/{type}/{id:path}/promote")
async def promote(type: str, id: str, body: PromoteBody, caller: Caller, knowledge: ScopedKnowledge) -> EntityVersion:
    """Promote an entity to Silver (requires empirical grounding) or Gold (requires `knowledge.gold:write`)."""
    ttl = timedelta(days=body.ttl_days) if body.ttl_days is not None else None
    return await knowledge.promote(
        type,
        id,
        tier=body.target_tier,
        actor=caller.principal,
        grounding=body.grounding,
        valid_to=body.valid_to,
        ttl=ttl,
    )


@router.post("/medallion/{type}/{id:path}/revoke")
async def revoke(type: str, id: str, body: RevokeBody, caller: Caller, knowledge: ScopedKnowledge) -> EntityVersion:
    """Revoke or supersede an entity immediately in valid time while preserving prior history."""
    return await knowledge.revoke(
        type,
        id,
        actor=caller.principal,
        reason=body.reason,
        superseded_by=body.superseded_by,
        valid_to=body.valid_to,
    )


def _end(which: str, type: str | None, id: str | None) -> Ref | None:
    if type is None and id is None:
        return None
    if type is None or id is None:
        raise SchemaViolationError(f"an end of a link is a type and an id: '{which}_type' and '{which}_id'")
    return Ref(type=type, id=id)
