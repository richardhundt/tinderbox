"""Scope-enforced facade (`GatedKnowledge`) over a `Knowledge` instance.

    view = GatedKnowledge(knowledge, await gate.scopes("Refund/support"))
    await view.get("Order", "O-1")          # allowed with Order:read
    await view.put("Order", {...})          # raises PermissionDeniedError without Order:write

Bridges `Gate` and `Knowledge` without coupling either component to the other:
`Gate` evaluates `noun:verb` rules, `Knowledge` performs storage operations,
and this module maps each read and write operation to its required scopes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta

from pydantic import JsonValue

from tinderbox.gate import READ, WRITE, PermissionDeniedError, Scopes
from tinderbox.knowledge import (
    DEFAULT_SILVER_TTL,
    AuthorityTier,
    Change,
    Delete,
    Entity,
    EntityVersion,
    Grounding,
    Join,
    Knowledge,
    Link,
    Merge,
    NotFoundError,
    ParsedQuery,
    Part,
    Patch,
    Put,
    ReachableHit,
    RecordStatus,
    Ref,
    SchemaViolationError,
    SearchHit,
)

MARKS = "knowledge.marks"
"""Owned noun guarding knowledge-base marks (`knowledge.marks:read` /
`knowledge.marks:write`). Because it is dot-qualified, `*` grants do not cover
it (see `tinderbox.gate.Scope.allows`)."""

SILVER = "knowledge.silver"
"""Owned noun guarding Silver medallion promotion and revocation (`knowledge.silver:write`).
Because it is dot-qualified, wildcard grants such as `*:write` never confer
Silver promotion authority."""

GOLD = "knowledge.gold"
"""Owned noun guarding Gold medallion promotion, mutation, and revocation (`knowledge.gold:write`).
Because it is dot-qualified, wildcard grants such as `*:write` never confer
Gold authority."""

__all__ = ["GOLD", "GatedKnowledge", "MARKS", "PermissionDeniedError", "SILVER"]


class GatedKnowledge:
    """A `Knowledge` facade enforcing a fixed `Scopes` snapshot.

    Permitted operations delegate transparently to `knowledge`; disallowed
    operations raise `PermissionDeniedError` (a `PermissionError`) before touching the store
    so callers cannot probe the existence of unreadable types.

    Instantiate per request or per turn so revoked grants take effect
    immediately on subsequent calls.

    Args:
        knowledge: Underlying `Knowledge` instance.
        scopes: `Scopes` snapshot to enforce.

    Subclass hooks:
        Override `require` to customize denial handling, `authorize_change` to alter
        per-change scope requirements, or `readable` to control which types
        untyped searches span.
    """

    def __init__(self, knowledge: Knowledge, scopes: Scopes) -> None:
        self.knowledge = knowledge
        self.scopes = scopes
        self.ontology = knowledge.ontology
        """Full ontology schema; `GatedKnowledge` restricts access to entity data, not type definitions."""

    def require(self, verb: str, noun: str) -> None:
        """Require `verb` on `noun`, raising `PermissionDeniedError` if not permitted."""
        self.scopes.require(verb, noun)

    def readable(self) -> list[str]:
        """Return the ontology entity-type labels readable under `self.scopes`."""
        return [one.label for one in self.ontology.entity_types if self.scopes.allows(READ, one.label)]

    # -- reads -------------------------------------------------------------------------

    async def get(self, type: str, id: str) -> Entity:
        self.require(READ, type)
        return await self.knowledge.get(type, id)

    async def find(
        self,
        type: str,
        query: ParsedQuery | None = None,
        *,
        scopes: Sequence[str] | None = None,
    ) -> list[Entity]:
        self.require(READ, type)
        return await self.knowledge.find(type, query, scopes=scopes)

    async def search(
        self,
        text: str,
        *,
        type: str | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 20,
        min_score: float = 0.5,
    ) -> list[SearchHit]:
        """Search readable entity types for `text`.

        If `type` is given, requires `read` on that type. If `type` is `None`,
        searches all readable entity types and returns results merged in
        standard search order (descending score, then type, then ID).
        """
        if type is not None:
            self.require(READ, type)
            return await self.knowledge.search(text, type=type, scopes=scopes, limit=limit, min_score=min_score)
        readable = self.readable()
        if len(readable) == len(self.ontology.entity_types):
            return await self.knowledge.search(text, scopes=scopes, limit=limit, min_score=min_score)
        found = [
            one
            for label in readable
            for one in await self.knowledge.search(text, type=label, scopes=scopes, limit=limit, min_score=min_score)
        ]
        return sorted(found, key=lambda one: (-one.score, one.entity.type, one.entity.id))[:limit]

    async def links(self, *, source: Ref | None = None, type: str | None = None, target: Ref | None = None) -> list[Link]:
        """Return links whose source and target types are both readable.

        Raises:
            PermissionDeniedError: If `source` or `target` names an unreadable entity type.
        """
        for end in (source, target):
            if end is not None:
                self.require(READ, end.type)
        found = await self.knowledge.links(source=source, type=type, target=target)
        return [link for link in found if self.scopes.allows(READ, link.source.type) and self.scopes.allows(READ, link.target.type)]

    async def neighbours(
        self,
        entity: Ref,
        type: str,
        *,
        incoming: bool = False,
        scopes: Sequence[str] | None = None,
    ) -> list[Entity]:
        """Return readable neighbours of `entity`, requiring `read` on `entity.type`."""
        self.require(READ, entity.type)
        found = await self.knowledge.neighbours(entity, type, incoming=incoming, scopes=scopes)
        return [neighbour for neighbour in found if self.scopes.allows(READ, neighbour.type)]

    async def reachable(
        self,
        entity: Ref,
        types: str | Sequence[str] | None = None,
        *,
        incoming: bool = False,
        max_depth: int | None = None,
        scopes: Sequence[str] | None = None,
    ) -> list[ReachableHit]:
        """Return readable entities reachable from `entity` without traversing unreadable types."""
        self.require(READ, entity.type)
        readable = self.readable()
        allowed = None if len(readable) == len(self.ontology.entity_types) else readable
        return await self.knowledge.reachable(
            entity,
            types,
            incoming=incoming,
            max_depth=max_depth,
            scopes=scopes,
            allowed_types=allowed,
        )

    async def list_scopes(self, type: str | None = None) -> list[str]:
        """Return sorted distinct entity scopes readable by this caller."""
        if type is not None:
            self.require(READ, type)
            return await self.knowledge.list_scopes(type=type)
        readable = self.readable()
        if len(readable) == len(self.ontology.entity_types):
            return await self.knowledge.list_scopes()
        found: set[str] = set()
        for label in readable:
            found.update(await self.knowledge.list_scopes(type=label))
        return sorted(found)

    # -- writes ------------------------------------------------------------------------

    def _require_tier(self, tier: AuthorityTier) -> None:
        if tier == "gold":
            self.require(WRITE, GOLD)
        elif tier == "silver":
            if not self.scopes.allows(WRITE, GOLD):
                self.require(WRITE, SILVER)

    async def _existing_tier(self, type: str, id: str) -> AuthorityTier | None:
        try:
            current = await self.knowledge.at(type, id)
        except (NotFoundError, SchemaViolationError):
            return None
        return current.tier

    def _target_id(self, change: Put | Patch | Merge | Delete) -> str | None:
        if isinstance(change, (Patch, Delete)):
            return change.id
        try:
            identity = self.ontology.entity_type(change.type).identity.name
        except SchemaViolationError:
            return None
        raw = change.properties.get(identity)
        return None if raw is None else str(raw)

    async def apply(self, changes: Sequence[Change], *, mark: tuple[str, JsonValue] | None = None) -> None:
        """Atomically authorize and apply `changes` (and optional `mark`).

        Every change and mark is checked up front; if any check fails,
        `PermissionDeniedError` is raised before any mutation runs. Writing
        `mark` requires `knowledge.marks:write`. Modifying or deleting existing
        Gold entities requires `knowledge.gold:write`.
        """
        for change in changes:
            self.authorize_change(change)
        for change in changes:
            if isinstance(change, (Put, Patch, Merge, Delete)):
                eid = self._target_id(change)
                if eid is not None:
                    existing_tier = await self._existing_tier(change.type, eid)
                    if existing_tier == "gold":
                        self.require(WRITE, GOLD)
                    elif existing_tier == "silver" and isinstance(change, Delete):
                        self._require_tier("silver")
        if mark is not None:
            self.require(WRITE, MARKS)
        await self.knowledge.apply(changes, mark=mark)

    async def mark(self, name: str) -> JsonValue | None:
        """Return mark `name`, requiring `knowledge.marks:read`."""
        self.require(READ, MARKS)
        return await self.knowledge.mark(name)

    def authorize_change(self, change: Change) -> None:
        """Verify the scopes required by `change`.

        Entity mutations (`Put`, `Patch`, `Merge`, `Delete`) require `write` on
        `change.type`, plus `knowledge.silver:write` or `knowledge.gold:write`
        when targeting those tiers. Link mutations (`Join`, `Part`) belong to
        their source and require `write` on `change.source.type` plus `read` on
        `change.target.type`.

        Raises:
            PermissionDeniedError: If any required scope is missing.
            TypeError: If `change` is not a recognized change type.
        """
        if isinstance(change, (Put, Patch, Merge)):
            self.require(WRITE, change.type)
            if change.tier in ("silver", "gold"):
                self._require_tier(change.tier)
            elif change.tier is None and isinstance(change, (Put, Merge)):
                try:
                    default_tier = self.ontology.entity_type(change.type).default_tier
                except SchemaViolationError:
                    default_tier = "bronze"
                if default_tier in ("silver", "gold"):
                    self._require_tier(default_tier)
        elif isinstance(change, Delete):
            self.require(WRITE, change.type)
        elif isinstance(change, (Join, Part)):  # pyright: ignore[reportUnnecessaryIsInstance]
            self.require(WRITE, change.source.type)
            self.require(READ, change.target.type)
        else:
            raise TypeError(f"{change!r} is not a change")

    async def put(self, type: str, properties: Mapping[str, JsonValue], *, scope: str | None = None) -> Entity:
        """Write an entity (requires `write` on `type`) and return it."""
        change = Put(type=type, properties=dict(properties), scope=scope)
        self.authorize_change(change)
        eid = self._target_id(change)
        if eid is not None and await self._existing_tier(type, eid) == "gold":
            self.require(WRITE, GOLD)
        return await self.knowledge.put(type, properties, scope=scope)

    async def patch(self, type: str, id: str, properties: Mapping[str, JsonValue], *, scope: str | None = None) -> Entity:
        """Patch an entity and return the updated record (requires `write` and `read` on `type`).

        Because the full entity is returned, write-only callers must submit a
        `Patch` via `apply` instead.
        """
        self.require(READ, type)
        self.authorize_change(Patch(type=type, id=id, properties=dict(properties), scope=scope))
        if await self._existing_tier(type, id) == "gold":
            self.require(WRITE, GOLD)
        return await self.knowledge.patch(type, id, properties, scope=scope)

    async def delete(self, type: str, id: str) -> None:
        self.require(WRITE, type)
        existing_tier = await self._existing_tier(type, id)
        if existing_tier in ("gold", "silver"):
            self._require_tier(existing_tier)
        await self.knowledge.delete(type, id)

    async def link(self, source: Ref, type: str, target: Ref) -> None:
        self.require(WRITE, source.type)
        self.require(READ, target.type)
        await self.knowledge.link(source, type, target)

    async def unlink(self, source: Ref, type: str, target: Ref) -> None:
        self.require(WRITE, source.type)
        self.require(READ, target.type)
        await self.knowledge.unlink(source, type, target)

    # -- bi-temporal & medallion operations --------------------------------------------

    async def history(self, type: str, id: str) -> list[EntityVersion]:
        self.require(READ, type)
        return await self.knowledge.history(type, id)

    async def at(self, type: str, id: str, *, valid_at: str | None = None, recorded_at: str | None = None) -> EntityVersion:
        self.require(READ, type)
        return await self.knowledge.at(type, id, valid_at=valid_at, recorded_at=recorded_at)

    async def find_versions(
        self,
        type: str,
        *,
        tier: AuthorityTier | None = None,
        min_tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        valid_at: str | None = None,
        recorded_at: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EntityVersion]:
        self.require(READ, type)
        return await self.knowledge.find_versions(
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

    async def history_since(
        self,
        after_seq: int = 0,
        *,
        types: Sequence[str] | None = None,
        tier: AuthorityTier | None = None,
        status: RecordStatus | None = None,
        scopes: Sequence[str] | None = None,
        limit: int = 100,
    ) -> list[EntityVersion]:
        if types is not None:
            for label in types:
                self.require(READ, label)
            eff_types: Sequence[str] = types
        else:
            eff_types = self.readable()
        return await self.knowledge.history_since(
            after_seq,
            types=eff_types,
            tier=tier,
            status=status,
            scopes=scopes,
            limit=limit,
        )

    async def promote(
        self,
        type: str,
        id: str,
        *,
        tier: AuthorityTier,
        actor: str,
        grounding: Grounding | str | None = None,
        valid_to: str | None = None,
        ttl: timedelta | None = DEFAULT_SILVER_TTL,
        allow_gold: bool = False,
    ) -> EntityVersion:
        self.require(WRITE, type)
        self.require(READ, type)
        existing_tier = await self._existing_tier(type, id)
        if existing_tier == "gold":
            self.require(WRITE, GOLD)
        gold_allowed = False
        if tier == "gold":
            self.require(WRITE, GOLD)
            gold_allowed = True
        elif tier == "silver":
            self._require_tier("silver")
        return await self.knowledge.promote(
            type,
            id,
            tier=tier,
            actor=actor,
            grounding=grounding,
            valid_to=valid_to,
            ttl=ttl,
            allow_gold=gold_allowed,
        )

    async def revoke(
        self,
        type: str,
        id: str,
        *,
        actor: str,
        reason: str | None = None,
        superseded_by: str | None = None,
        valid_to: str | None = None,
    ) -> EntityVersion:
        self.require(WRITE, type)
        self.require(READ, type)
        existing_tier = await self._existing_tier(type, id)
        if existing_tier in ("gold", "silver"):
            self._require_tier(existing_tier)
        return await self.knowledge.revoke(
            type,
            id,
            actor=actor,
            reason=reason,
            superseded_by=superseded_by,
            valid_to=valid_to,
        )
