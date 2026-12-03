"""Which facts a message makes: what a deployment says, by protocol and by
message.

    Refund:
      RequestReturn:
        - entity: Return
          id: returnId                               # the identity, from a parameter of the message
          set: {order: orderId, item: item}          # a property, from a parameter
        - link: of_order
          from: {Return: returnId}
          to: {Order: orderId}

A value is always a parameter of the message, never a constant.  A message
binds each of its parameters once in an enactment, so a fact that is
written twice, or late, is the same fact.  That is what lets the bridge
apply an entry more than once, and one entry after a later one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from flint.model.models import Adornment
from flint.model.protocol import Protocol
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tinderbox.knowledge import Change, Join, Merge, Ontology, Ref


class BadFacts(ValueError):
    """What a deployment says of the facts of a message does not fit its
    protocols or its ontology."""


class EntityFact(BaseModel):
    """An entity that a message makes or adds to: the entity is made when
    it is not there, and each property under ``set`` gets the value of its
    parameter."""

    model_config = ConfigDict(extra="forbid")

    entity: str
    """The type of the entity."""
    id: str
    """The parameter that is its identity."""
    set: dict[str, str] = {}
    """For a property of the entity, the parameter that it gets."""


class LinkFact(BaseModel):
    """A link that a message makes, between two entities that are there."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    link: str
    """The type of the relationship."""
    source: dict[str, str] = Field(alias="from")
    """One entity: its type, and the parameter that is its identity."""
    target: dict[str, str] = Field(alias="to")

    @model_validator(mode="after")
    def one_at_each_end(self) -> LinkFact:
        for name, end in (("from", self.source), ("to", self.target)):
            if len(end) != 1:
                raise ValueError(f"'{name}' names one entity, as its type and the parameter of its identity: {end!r}")
        return self

    def ends(self) -> tuple[tuple[str, str], tuple[str, str]]:
        """The source and the target, each as a type and a parameter."""
        return next(iter(self.source.items())), next(iter(self.target.items()))


Fact = EntityFact | LinkFact


class Facts(BaseModel):
    """For a protocol, by its name, and a message of it: the facts that
    the message makes."""

    model_config = ConfigDict(extra="forbid")

    by_protocol: dict[str, dict[str, list[Fact]]] = {}

    @classmethod
    def of(cls, given: Mapping[str, Any]) -> Facts:
        """The facts of a mapping as a deployment file has it."""
        return cls.model_validate({"by_protocol": given})

    def of_message(self, protocol: str, message: str) -> list[Fact]:
        return self.by_protocol.get(protocol, {}).get(message, [])

    def check(self, protocols: Iterable[Protocol], ontology: Ontology) -> None:
        """``BadFacts``, unless each protocol, message and parameter that
        is named is there, and each entity type, property and relationship
        is the ontology's."""
        known = {protocol.name: protocol for protocol in protocols}
        for name, by_message in self.by_protocol.items():
            if name not in known:
                raise BadFacts(f"there is no protocol '{name}': the protocols are {', '.join(known) or 'none'}")
            messages = {message.name: message for message in known[name].messages}
            for message, facts in by_message.items():
                if message not in messages:
                    raise BadFacts(f"'{message}' is no message of protocol '{name}'")
                bound = {parameter.name for parameter in messages[message].parameters if parameter.adornment is not Adornment.NIL}
                where = f"{name}.{message}"
                for fact in facts:
                    self._check(fact, where, bound, ontology)

    def _check(self, fact: Fact, where: str, bound: set[str], ontology: Ontology) -> None:
        def parameter(named: str) -> None:
            if named not in bound:
                raise BadFacts(f"{where} has no value for '{named}': a fact is made from a parameter that the message binds, and it binds {', '.join(sorted(bound))}")

        def entity_type(label: str) -> Any:
            found = next((one for one in ontology.entity_types if one.label == label), None)
            if found is None:
                raise BadFacts(f"{where}: the ontology has no entity type '{label}'")
            return found

        if isinstance(fact, EntityFact):
            described = entity_type(fact.entity)
            parameter(fact.id)
            for name, named in fact.set.items():
                parameter(named)
                if described.named(name) is None:
                    raise BadFacts(f"{where}: '{name}' is not a property of '{fact.entity}'")
                if name == described.identity.name:
                    raise BadFacts(f"{where}: '{name}' is the identity of '{fact.entity}', which 'id' gives")
            return
        (source, source_id), (target, target_id) = fact.ends()
        for label in (source, target):
            entity_type(label)
        for named in (source_id, target_id):
            parameter(named)
        if not ontology.joins(source, fact.link, target):
            raise BadFacts(f"{where}: no relationship '{fact.link}' joins a {source} to a {target}")

    def changes(self, protocol: str, message: str, values: Mapping[str, Any], ontology: Ontology) -> list[Change]:
        """The changes that *message* of *protocol* makes, with *values*
        for its parameters."""
        made: list[Change] = []
        for fact in self.of_message(protocol, message):
            if isinstance(fact, EntityFact):
                identity = ontology.entity_type(fact.entity).identity.name
                properties = {identity: values[fact.id], **{name: values[named] for name, named in fact.set.items()}}
                made.append(Merge(type=fact.entity, properties=properties))
            else:
                (source, source_id), (target, target_id) = fact.ends()
                made.append(Join(source=Ref(type=source, id=str(values[source_id])), type=fact.link, target=Ref(type=target, id=str(values[target_id]))))
        return made
