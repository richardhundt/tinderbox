"""The knowledge service as tools of an agent.

    support = AgentActor(refund, model, toolsets=[KnowledgeTools(service)])

Five tools, and each one only reads.  Each call is answered through the
scopes of the role whose turn it is, as the gate has those scopes at the
moment of the call.  So an agent reads what its role may read, and no
more.

    knowledge_types        which types the role may read, with their properties
    knowledge_get          one entity
    knowledge_find         the entities of a type, by conditions in PostgREST's syntax
    knowledge_search       entities by a text, also a part of one or one with a mistake
    knowledge_neighbours   the entities one link away

When the role may not read something, or the thing does not exist, the
model sees a failed call that it need not try again (Pydantic AI's
``ToolFailed``).  When the model wrote a query wrong, the tool returns what
is wrong and asks the model to try again (``ModelRetry``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
from typing import Any

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.toolsets import FunctionToolset

from tinderbox.actors import TurnContext
from tinderbox.gate import READ
from tinderbox.knowledge import Knowledge, NotFound, Ref, parse_query_params
from tinderbox.service import KnowledgeService

DESCRIPTIONS: dict[str, str] = {
    "types": "List what you may read in the knowledge base: each type of entity with its properties, and the relationships between them. Call this first.",
    "get": "Read one entity of the knowledge base, by its type and its id.",
    "find": (
        "List the entities of one type. `query` holds conditions in PostgREST's syntax, each a property and `operator.value`: "
        '{"price": "gt.100"}, {"status": "in.(open,held)"}, {"note": "ilike.*shoes*"}, {"paid": "is.null"}. '
        'Operators: eq, neq, gt, gte, lt, lte, like, ilike, in, is. Also "order": "price.desc", "limit": "5", "offset": "5", '
        '"select": "price,note", and "or": "(paid.is.false,price.gt.100)".'
    ),
    "search": "Find entities by a text in one of their text properties. A part of the text is enough, and a spelling mistake is tolerated. Give three characters or more. Each result has a score from 0 to 1.",
    "neighbours": "Read the entities that one entity is linked to by a relationship: its targets, or with `incoming` the entities that link to it.",
}
"""The description of each tool that the model is shown.  A deployment
replaces a description with ``descriptions=``."""


class KnowledgeTools(FunctionToolset[TurnContext]):
    """The tools with which an agent reads the knowledge base.

    One instance serves every turn.  A call is made as the role of the turn
    that the call belongs to, ``Protocol/role``, and the service asks the
    gate for that role's scopes at each call.

    A subclass can override one step: ``role`` returns the role that a
    call is made as, ``seen`` returns the knowledge base for a call, and
    ``answer`` decides what the model is told when a read is refused.
    """

    def __init__(self, service: KnowledgeService, *, prefix: str = "knowledge_", descriptions: Mapping[str, str] | None = None, limit: int = 20) -> None:
        super().__init__()
        unknown = sorted(set(descriptions or {}) - set(DESCRIPTIONS))
        if len(unknown) > 0:
            raise ValueError(f"there is no tool {', '.join(unknown)}: the tools are {', '.join(DESCRIPTIONS)}")
        self.service = service
        self.limit = limit
        """How many entities a list returns when the model does not give a
        limit."""
        texts = {**DESCRIPTIONS, **(descriptions or {})}
        self.add_function(self.types, takes_ctx=True, name=f"{prefix}types", description=texts["types"])
        self.add_function(self.get, takes_ctx=True, name=f"{prefix}get", description=texts["get"])
        self.add_function(self.find, takes_ctx=True, name=f"{prefix}find", description=texts["find"])
        self.add_function(self.search, takes_ctx=True, name=f"{prefix}search", description=texts["search"])
        self.add_function(self.neighbours, takes_ctx=True, name=f"{prefix}neighbours", description=texts["neighbours"])

    # -- whose call it is --------------------------------------------------------------

    def role(self, ctx: RunContext[TurnContext]) -> str:
        """The role that a call is made as: the role of the turn,
        qualified by the name of its protocol."""
        return f"{ctx.deps.protocol.name}/{ctx.deps.turn['role']}"

    async def seen(self, ctx: RunContext[TurnContext]) -> Knowledge:
        """The knowledge base, as the role of the turn may read it now."""
        return await self.service.seen(self.role(ctx))

    async def answer(self, reading: Awaitable[Any]) -> Any:
        """Await *reading* and return its result.  A read that is refused,
        or of something that does not exist, raises ``ToolFailed``, which
        the model sees as a failed call.  A query that does not fit raises
        ``ModelRetry``, so the model tries again."""
        try:
            return await reading
        except (PermissionError, NotFound) as error:
            raise ToolFailed(str(error)) from error
        except ValueError as error:
            # A query that is not in the syntax, or that the ontology does not bear; a search that is too short.
            raise ModelRetry(str(error)) from error

    # -- the tools ---------------------------------------------------------------------

    async def types(self, ctx: RunContext[TurnContext]) -> dict[str, Any]:
        return await self.answer(self._types(ctx))

    async def _types(self, ctx: RunContext[TurnContext]) -> dict[str, Any]:
        scopes = await self.service.scopes(self.role(ctx))
        ontology = self.service.knowledge.ontology
        readable = [one for one in ontology.entity_types if scopes.allows(READ, one.label)]
        labels = {one.label for one in readable}
        used = {described.type for one in readable for described in one.properties}
        return {
            "types": [one.model_dump(exclude_none=True) for one in readable],
            "relationships": [one.model_dump(exclude_none=True) for one in ontology.relationships if one.source in labels and one.target in labels],
            "enumerations": {name: [value.model_dump(exclude_none=True) for value in values] for name, values in ontology.enumerations.items() if name in used},
        }

    async def get(self, ctx: RunContext[TurnContext], type: str, id: str) -> dict[str, Any]:
        """
        Args:
            type: The type of the entity, as `knowledge_types` names it.
            id: The id of the entity: the value of its identity property.
        """
        return await self.answer(self._get(ctx, type, id))

    async def _get(self, ctx: RunContext[TurnContext], type: str, id: str) -> dict[str, Any]:
        return (await (await self.seen(ctx)).get(type, id)).model_dump()

    async def find(self, ctx: RunContext[TurnContext], type: str, query: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """
        Args:
            type: The type of the entities, as `knowledge_types` names it.
            query: Conditions, order, limit and select, in PostgREST's syntax. Left out: the first entities by their id.
        """
        return await self.answer(self._find(ctx, type, query))

    async def _find(self, ctx: RunContext[TurnContext], type: str, query: dict[str, str] | None) -> list[dict[str, Any]]:
        parsed = parse_query_params({"limit": str(self.limit), **(query or {})})
        return [one.model_dump() for one in await (await self.seen(ctx)).find(type, parsed)]

    async def search(self, ctx: RunContext[TurnContext], text: str, type: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        """
        Args:
            text: The text to look for.
            type: Look in one type only. Left out: in every type that you may read.
            limit: How many results at most.
        """
        return await self.answer(self._search(ctx, text, type, limit))

    async def _search(self, ctx: RunContext[TurnContext], text: str, type: str | None, limit: int) -> list[dict[str, Any]]:
        return [one.model_dump() for one in await (await self.seen(ctx)).search(text, type=type, limit=limit)]

    async def neighbours(self, ctx: RunContext[TurnContext], type: str, id: str, relationship: str, incoming: bool = False) -> list[dict[str, Any]]:
        """
        Args:
            type: The type of the entity.
            id: The id of the entity.
            relationship: The type of the relationship, as `knowledge_types` names it.
            incoming: False for the entities that this one links to; true for the ones that link to it.
        """
        return await self.answer(self._neighbours(ctx, type, id, relationship, incoming))

    async def _neighbours(self, ctx: RunContext[TurnContext], type: str, id: str, relationship: str, incoming: bool) -> list[dict[str, Any]]:
        found = await (await self.seen(ctx)).neighbours(Ref(type=type, id=id), relationship, incoming=incoming)
        return [one.model_dump() for one in found]
