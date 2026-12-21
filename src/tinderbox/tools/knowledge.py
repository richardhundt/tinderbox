"""Read-only Pydantic AI toolset over ``KnowledgeService``.

    support = AgentActor(refund, model, toolsets=[KnowledgeTools(service)])

Exposes five read-only tools evaluated against the current turn role's gate
scopes at call time:

    knowledge_types        readable entity types, properties, and relationships
    knowledge_get          single entity lookup by type and ID
    knowledge_find         filtered entity listing using PostgREST query syntax
    knowledge_search       fuzzy/substring text search across readable types
    knowledge_neighbours   adjacent entities one relationship hop away

Permission denials and missing entities raise Pydantic AI's ``ToolFailed``
(non-retryable failure). Malformed queries raise ``ModelRetry`` so the model
can correct and retry its query.
"""

from __future__ import annotations

from collections.abc import Awaitable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.toolsets import FunctionToolset

from tinderbox.actors import TurnContext
from tinderbox.gate import READ
from tinderbox.knowledge import TIER_RANK, AuthorityTier, Entity, Knowledge, NotFoundError, Ref, parse_query_params, validate_scope
from tinderbox.service import KnowledgeService

DESCRIPTIONS: dict[str, str] = {
    "types": "List what you may read in the knowledge base: each type of entity with its properties, and the relationships between them (only needed if the schema is absent from your instructions).",
    "get": "Read one entity of the knowledge base, by its type and its id.",
    "find": (
        "List the entities of one type. `query` holds conditions in PostgREST's syntax, each a property and `operator.value`: "
        '{"price": "gt.100"}, {"status": "in.(open,held)"}, {"note": "ilike.*shoes*"}, {"paid": "is.null"}. '
        'Operators: eq, neq, gt, gte, lt, lte, like, ilike, in, is. Also "order": "price.desc", "limit": "5", "offset": "5", '
        '"select": "price,note", and "or": "(paid.is.false,price.gt.100)". To fetch a single entity by id, prefer `knowledge_get(type, id)`. '
        "Optional top-level `limit` caps the number of returned entities."
    ),
    "search": "Find entities by a text in one of their text properties. A part of the text is enough, and a spelling mistake is tolerated. Give three characters or more. Each result has a score from 0 to 1.",
    "neighbours": "Read the entities that one entity is linked to by a relationship: its targets, or with `incoming` the entities that link to it.",
}
"""Default tool descriptions shown to the model; override via ``descriptions=``."""


class KnowledgeTools(FunctionToolset[TurnContext]):
    """Pydantic AI ``FunctionToolset`` giving agents scoped read access to the knowledge base.

    A single instance can be shared across all turns. Each tool invocation runs
    as the active turn's ``Protocol/role``, and ``KnowledgeService`` resolves
    that role's current gate scopes on every call.

    Args:
        service: Backing ``KnowledgeService`` instance.
        prefix: Prefix prepended to registered tool names (default: ``"knowledge_"``).
        descriptions: Optional mapping overriding entries in ``DESCRIPTIONS``.
        limit: Default maximum number of entities returned by ``find`` when
            the model omits a limit.

    Raises:
        ValueError: If ``descriptions`` contains an unknown tool key.

    Subclass hooks:
        Override ``role`` to customize the caller identity,
        ``scoped_knowledge`` to customize the scoped ``Knowledge`` view, or
        ``run_read`` to customize error translation.
    """

    def __init__(
        self,
        service: KnowledgeService,
        *,
        prefix: str = "knowledge_",
        descriptions: Mapping[str, str] | None = None,
        limit: int = 20,
        include_types: bool = True,
        min_tier: AuthorityTier | None = None,
        active_only: bool = False,
        scopes: Sequence[str] | None = None,
    ) -> None:
        super().__init__()
        unknown = sorted(set(descriptions or {}) - set(DESCRIPTIONS))
        if len(unknown) > 0:
            raise ValueError(f"there is no tool {', '.join(unknown)}: the tools are {', '.join(DESCRIPTIONS)}")
        self.service = service
        self.limit = limit
        """Default maximum number of entities returned when the model omits a limit."""
        self.min_tier = min_tier
        """Optional minimum medallion authority tier visible through these read tools."""
        self.active_only = active_only
        """If ``True``, excludes expired, revoked, and superseded records at read time."""
        self.scopes: tuple[str, ...] | None = (
            tuple(dict.fromkeys(validate_scope(one) for one in scopes)) if scopes is not None else None
        )
        """Optional knowledge-graph scope partition restricting every read tool call."""
        texts = {**DESCRIPTIONS, **(descriptions or {})}
        if include_types:
            self.add_function(self.types, takes_ctx=True, name=f"{prefix}types", description=texts["types"])
        self.add_function(self.get, takes_ctx=True, name=f"{prefix}get", description=texts["get"])
        self.add_function(self.find, takes_ctx=True, name=f"{prefix}find", description=texts["find"])
        self.add_function(self.search, takes_ctx=True, name=f"{prefix}search", description=texts["search"])
        self.add_function(self.neighbours, takes_ctx=True, name=f"{prefix}neighbours", description=texts["neighbours"])

    def _effective_scopes(self, requested: Sequence[str] | None) -> tuple[str, ...] | None:
        norm = tuple(dict.fromkeys(validate_scope(one) for one in requested)) if requested is not None else None
        if self.scopes is None:
            return norm
        if norm is None:
            return self.scopes
        allowed = set(self.scopes)
        return tuple(one for one in norm if one in allowed)

    async def _visible(self, kb: Knowledge, entity: Entity) -> bool:
        if self.scopes is not None and entity.scope not in self.scopes:
            return False
        if self.min_tier is None and not self.active_only:
            return True
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ") if self.active_only else None
        try:
            ver = await kb.at(entity.type, entity.id, valid_at=now_iso)
        except NotFoundError:
            return False
        if self.active_only and ver.status != "active":
            return False
        if self.min_tier is not None and TIER_RANK[ver.tier] > TIER_RANK[self.min_tier]:
            return False
        return True

    # -- caller identity and error handling --------------------------------------------

    def role(self, ctx: RunContext[TurnContext]) -> str:
        """Return the protocol-qualified role identity (``Protocol/role``) for the active turn."""
        return f"{ctx.deps.protocol.name}/{ctx.deps.turn['role']}"

    async def scoped_knowledge(self, ctx: RunContext[TurnContext]) -> Knowledge:
        """Return the ``Knowledge`` view scoped to the active turn's role."""
        return await self.service.for_role(self.role(ctx))

    async def run_read(self, reading: Awaitable[Any]) -> Any:
        """Await ``reading`` and translate service errors into Pydantic AI tool exceptions.

        Raises:
            ToolFailed: On ``PermissionError`` or ``NotFoundError`` (non-retryable).
            ModelRetry: On ``ValueError`` (malformed or invalid query).
        """
        try:
            return await reading
        except (PermissionError, NotFoundError) as error:
            raise ToolFailed(str(error)) from error
        except ValueError as error:
            # Malformed query syntax, unknown ontology property, or search text too short.
            raise ModelRetry(str(error)) from error

    # -- read-only tools ---------------------------------------------------------------

    async def types(self, ctx: RunContext[TurnContext]) -> dict[str, Any]:
        return await self.run_read(self._types(ctx))

    async def _types(self, ctx: RunContext[TurnContext]) -> dict[str, Any]:
        scopes = await self.service.scopes(self.role(ctx))
        ontology = self.service.knowledge.ontology
        readable = [one for one in ontology.entity_types if scopes.allows(READ, one.label)]
        labels = {one.label for one in readable}
        used = {described.type for one in readable for described in one.properties}
        def _clean(d: dict[str, Any]) -> dict[str, Any]:
            out = {k: v for k, v in d.items() if k != "extensions" or v}
            if "properties" in out:
                out["properties"] = [{k: v for k, v in p.items() if k != "extensions" or v} for p in out["properties"]]
            return out

        return {
            "types": [_clean(one.model_dump(exclude_none=True)) for one in readable],
            "relationships": [one.model_dump(exclude_none=True) for one in ontology.relationships if one.source in labels and one.target in labels],
            "enumerations": {name: [value.model_dump(exclude_none=True) for value in values] for name, values in ontology.enumerations.items() if name in used},
        }

    async def get(self, ctx: RunContext[TurnContext], type: str, id: str) -> dict[str, Any]:
        """
        Args:
            type: The type of the entity, as `knowledge_types` names it.
            id: The id of the entity: the value of its identity property.
        """
        return await self.run_read(self._get(ctx, type, id))

    async def _get(self, ctx: RunContext[TurnContext], type: str, id: str) -> dict[str, Any]:
        kb = await self.scoped_knowledge(ctx)
        entity = await kb.get(type, id)
        if not await self._visible(kb, entity):
            raise NotFoundError(f"there is no visible {type} '{id}'")
        return entity.model_dump()

    async def find(
        self,
        ctx: RunContext[TurnContext],
        type: str,
        query: dict[str, str] | None = None,
        limit: int | None = None,
        scopes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Args:
            type: The type of the entities, as `knowledge_types` names it.
            query: Conditions, order, limit and select, in PostgREST's syntax. Left out: the first entities by their id.
            limit: Optional maximum number of entities to return.
            scopes: Optional knowledge-graph scopes to restrict results.
        """
        return await self.run_read(self._find(ctx, type, query, limit, scopes))

    async def _find(
        self,
        ctx: RunContext[TurnContext],
        type: str,
        query: dict[str, str] | None,
        limit: int | None = None,
        scopes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        eff_scopes = self._effective_scopes(scopes)
        q = dict(query or {})
        if limit is not None and "limit" not in q:
            q["limit"] = str(limit)
        raw_id = q.get("id")
        non_meta_keys = {k for k in q if k not in {"limit", "offset", "order", "select"}}
        if isinstance(raw_id, str) and non_meta_keys == {"id"}:
            other_ops = ("neq.", "gt.", "gte.", "lt.", "lte.", "like.", "ilike.", "in.", "is.")
            if raw_id.startswith("eq."):
                target_id = raw_id[3:]
            elif not raw_id.startswith(other_ops):
                target_id = raw_id
            else:
                target_id = ""
            if target_id:
                kb = await self.scoped_knowledge(ctx)
                try:
                    entity = await kb.get(type, target_id)
                    if eff_scopes is not None and entity.scope not in eff_scopes:
                        return []
                    return [entity.model_dump()] if await self._visible(kb, entity) else []
                except NotFoundError:
                    return []
        kb = await self.scoped_knowledge(ctx)
        parsed = parse_query_params({"limit": str(self.limit), **q})
        found = await kb.find(type, parsed, scopes=eff_scopes)
        return [one.model_dump() for one in found if await self._visible(kb, one)]

    async def search(
        self,
        ctx: RunContext[TurnContext],
        text: str,
        type: str | None = None,
        limit: int = 10,
        scopes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Args:
            text: The text to look for.
            type: Look in one type only. Left out: in every type that you may read.
            limit: How many results at most.
            scopes: Optional knowledge-graph scopes to restrict results.
        """
        return await self.run_read(self._search(ctx, text, type, limit, scopes))

    async def _search(
        self,
        ctx: RunContext[TurnContext],
        text: str,
        type: str | None,
        limit: int,
        scopes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        kb = await self.scoped_knowledge(ctx)
        eff_scopes = self._effective_scopes(scopes)
        hits = await kb.search(text, type=type, scopes=eff_scopes, limit=limit)
        return [one.model_dump() for one in hits if await self._visible(kb, one.entity)]

    async def neighbours(
        self,
        ctx: RunContext[TurnContext],
        type: str,
        id: str,
        relationship: str,
        incoming: bool = False,
        scopes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Args:
            type: The type of the entity.
            id: The id of the entity.
            relationship: The type of the relationship, as `knowledge_types` names it.
            incoming: False for the entities that this one links to; true for the ones that link to it.
            scopes: Optional knowledge-graph scopes to restrict neighbouring entities.
        """
        return await self.run_read(self._neighbours(ctx, type, id, relationship, incoming, scopes))

    async def _neighbours(
        self,
        ctx: RunContext[TurnContext],
        type: str,
        id: str,
        relationship: str,
        incoming: bool,
        scopes: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        kb = await self.scoped_knowledge(ctx)
        eff_scopes = self._effective_scopes(scopes)
        found = await kb.neighbours(Ref(type=type, id=id), relationship, incoming=incoming, scopes=eff_scopes)
        return [one.model_dump() for one in found if await self._visible(kb, one)]
