"""Declarative message-to-fact mappings, keyed by protocol and message name.

Example deployment declaration::

    Refund:
      RequestReturn:
        - entity: Return
          id: returnId                               # entity identity from a message parameter
          set: {order: orderId, item: item}          # properties mapped from message parameters
        - link: of_order
          from: {Return: returnId}
          to: {Order: orderId}

Every value is sourced from a message parameter, never a literal constant.
Because a message binds each parameter once per enactment, re-applying or
late-applying a fact produces the identical result. This idempotency allows the
bridge to safely retry entries out of order or more than once.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from charter.model.models import Adornment
from charter.model.protocol import Protocol
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tinderbox.knowledge import AuthorityTier, Change, Grounding, Join, Merge, Ontology, Ref, parse_duration, validate_scope


class InvalidFactsError(ValueError):
    """Raised when declared message facts do not conform to the protocols or ontology."""


class EntityFact(BaseModel):
    """Fact that creates or updates an entity from a message's parameters.

    Creates the entity if it does not exist and assigns each property in ``set``
    from the corresponding message parameter. Optional ``tier``, ``ttl``, and
    ``grounding`` override the bridge and entity-type medallion defaults.
    """

    model_config = ConfigDict(extra="forbid")

    entity: str
    """Target entity type label."""
    id: str
    """Message parameter supplying the entity's identity value."""
    set: dict[str, str] = {}
    """Mapping from entity property name to message parameter name."""
    scope: str | None = None
    """Optional knowledge-graph scope override for projected entities."""
    tier: AuthorityTier | None = None
    """Optional medallion tier override for this projection."""
    ttl: str | None = None
    """Optional valid-time TTL shorthand (e.g. ``'7d'``, ``'24h'``) for this projection."""
    grounding: str | None = None
    """Optional grounding summary override (defaults to ``'<Protocol>.<Message>'``)."""

    @field_validator("ttl")
    @classmethod
    def _check_ttl(cls, value: str | None) -> str | None:
        if value is not None:
            parse_duration(value)
        return value

    @field_validator("scope")
    @classmethod
    def _check_scope(cls, value: str | None) -> str | None:
        if value is not None:
            return validate_scope(value)
        return value


class LinkFact(BaseModel):
    """Fact that creates a directed link between two existing entities."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    link: str
    """Relationship type name."""
    source: dict[str, str] = Field(alias="from")
    """Single-entry ``{entity_type: parameter_name}`` mapping for the source entity (alias ``from``)."""
    target: dict[str, str] = Field(alias="to")
    """Single-entry ``{entity_type: parameter_name}`` mapping for the target entity (alias ``to``)."""

    @model_validator(mode="after")
    def one_at_each_end(self) -> LinkFact:
        for name, end in (("from", self.source), ("to", self.target)):
            if len(end) != 1:
                raise ValueError(f"'{name}' names one entity, as its type and the parameter of its identity: {end!r}")
        return self

    def ends(self) -> tuple[tuple[str, str], tuple[str, str]]:
        """Return ``((source_type, source_param), (target_type, target_param))``."""
        return next(iter(self.source.items())), next(iter(self.target.items()))


Fact = EntityFact | LinkFact


class Facts(BaseModel):
    """Message-to-fact declarations keyed by protocol name and message name."""

    model_config = ConfigDict(extra="forbid")

    by_protocol: dict[str, dict[str, list[Fact]]] = {}

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> Facts:
        """Validate and construct ``Facts`` from *mapping* in deployment-file mapping format."""
        return cls.model_validate({"by_protocol": mapping})

    def for_message(self, protocol: str, message: str) -> list[Fact]:
        """Return the declared facts for *message* in *protocol*, or an empty list."""
        return self.by_protocol.get(protocol, {}).get(message, [])

    def validate(self, protocols: Iterable[Protocol], ontology: Ontology) -> None:
        """Validate all fact declarations against *protocols* and *ontology*.

        Raises:
            InvalidFactsError: If any referenced protocol, message, bound parameter, entity
                type, property, or relationship is missing or invalid (including
                assigning the identity property inside ``set``).
        """
        known: dict[str, list[Protocol]] = {}
        for protocol in protocols:
            known.setdefault(protocol.name, []).append(protocol)
        for name, by_message in self.by_protocol.items():
            if name not in known:
                raise InvalidFactsError(f"there is no protocol '{name}': the protocols are {', '.join(known) or 'none'}")
            versions = known[name]
            for message, facts in by_message.items():
                matching = [found for version in versions for found in version.messages if found.name == message]
                if not matching:
                    raise InvalidFactsError(f"'{message}' is no message of protocol '{name}'")
                bound = {parameter.name for found in matching for parameter in found.parameters if parameter.adornment is not Adornment.NIL}
                location = f"{name}.{message}"
                for fact in facts:
                    self._validate_fact(fact, location, bound, ontology)

    def _validate_fact(self, fact: Fact, location: str, bound: set[str], ontology: Ontology) -> None:
        def parameter(named: str) -> None:
            if named not in bound:
                raise InvalidFactsError(f"{location} has no value for '{named}': a fact is made from a parameter that the message binds, and it binds {', '.join(sorted(bound))}")

        def entity_type(label: str) -> Any:
            found = next((one for one in ontology.entity_types if one.label == label), None)
            if found is None:
                raise InvalidFactsError(f"{location}: the ontology has no entity type '{label}'")
            return found

        if isinstance(fact, EntityFact):
            schema = entity_type(fact.entity)
            parameter(fact.id)
            for name, named in fact.set.items():
                parameter(named)
                if schema.get_property(name) is None:
                    raise InvalidFactsError(f"{location}: '{name}' is not a property of '{fact.entity}'")
                if name == schema.identity.name:
                    raise InvalidFactsError(f"{location}: '{name}' is the identity of '{fact.entity}', which 'id' gives")
            return
        (source, source_id), (target, target_id) = fact.ends()
        for label in (source, target):
            entity_type(label)
        for named in (source_id, target_id):
            parameter(named)
        if not ontology.joins(source, fact.link, target):
            raise InvalidFactsError(f"{location}: no relationship '{fact.link}' joins a {source} to a {target}")

    @staticmethod
    def resolved_tier(fact: EntityFact, ontology: Ontology, *, default_tier: AuthorityTier | None = None) -> AuthorityTier:
        """Resolve effective medallion tier with precedence: per-fact > bridge default > entity-type default > bronze."""
        if fact.tier is not None:
            return fact.tier
        if default_tier is not None:
            return default_tier
        return ontology.entity_type(fact.entity).default_tier

    def changes(
        self,
        protocol: str,
        message: str,
        values: Mapping[str, Any],
        ontology: Ontology,
        *,
        default_tier: AuthorityTier | None = None,
        actor: str | None = None,
    ) -> list[Change]:
        """Build knowledge base ``Change`` operations for *message* of *protocol* using parameter *values*."""
        made: list[Change] = []
        now_dt = datetime.now(timezone.utc)
        for fact in self.for_message(protocol, message):
            if isinstance(fact, EntityFact):
                et = ontology.entity_type(fact.entity)
                identity = et.identity.name
                properties = {identity: values[fact.id], **{name: values[named] for name, named in fact.set.items()}}
                has_medallion = (
                    fact.tier is not None
                    or default_tier is not None
                    or fact.ttl is not None
                    or fact.grounding is not None
                    or actor is not None
                    or "tinderbox" in et.extensions
                )
                if not has_medallion:
                    made.append(Merge(type=fact.entity, properties=properties, scope=fact.scope))
                else:
                    eff_tier = self.resolved_tier(fact, ontology, default_tier=default_tier)
                    ttl_delta = parse_duration(fact.ttl)
                    if ttl_delta is None and eff_tier == "bronze":
                        ttl_delta = et.bronze_ttl
                    elif ttl_delta is None and eff_tier == "silver":
                        ttl_delta = et.silver_ttl
                    valid_to = (now_dt + ttl_delta).strftime("%Y-%m-%dT%H:%M:%S.%fZ") if (ttl_delta is not None and eff_tier != "gold") else None
                    grounding = Grounding(
                        scheme="protocol",
                        summary=fact.grounding or f"{protocol}.{message}",
                        verifier=actor or "bridge",
                    )
                    made.append(
                        Merge(
                            type=fact.entity,
                            properties=properties,
                            scope=fact.scope,
                            tier=eff_tier,
                            valid_to=valid_to,
                            authored_by=actor or f"bridge:{protocol}/{message}",
                            grounding=grounding,
                        )
                    )
            else:
                (source, source_id), (target, target_id) = fact.ends()
                made.append(Join(source=Ref(type=source, id=str(values[source_id])), type=fact.link, target=Ref(type=target, id=str(values[target_id]))))
        return made
