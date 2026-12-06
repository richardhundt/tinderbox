"""Ontology-validated entity and relationship knowledge base.

Reads and writes typed entities, relationships, filtered queries, and trigram
full-text searches against a persisted ``Ontology``::

    ontology = Ontology.model_validate({...})                 # platform ontology shape
    knowledge = KnowledgeBase.create(SqliteStore.create("knowledge.sqlite"), ontology)
    knowledge = KnowledgeBase(SqliteStore.open("knowledge.sqlite"))     # later: loads stored ontology

    await knowledge.put("Order", {"order_id": "O-1", "price": "89.90"})
    await knowledge.link(Ref(type="Order", id="O-1"), "placed_by", Ref(type="Customer", id="C-7"))
    await knowledge.get("Order", "O-1")
    await knowledge.find("Order", parse_query_params({"price": "gt.50", "order": "price.desc"}))
    await knowledge.neighbours(Ref(type="Order", id="O-1"), "placed_by")
    await knowledge.search("mueler")                          # trigram search tolerates typos

Storage uses three fixed core tables regardless of the ontology—no per-type
tables and no ontology-derived DDL—and persists the ontology alongside the data
as a JSON document. ``Store`` defines the persistence port and ``SqliteStore`` is
the built-in SQLite implementation.

Architecture:
    Standalone piece; depends only on Pydantic and imports no other Tinderbox
    piece. Has no knowledge of logs, principals, protocols, or HTTP.

See ``docs/knowledge.md`` for rules, design decisions, and limits.
"""

from tinderbox.knowledge.base import DoesNotFit, Knowledge, KnowledgeBase, NoOntology, fold, trigrams
from tinderbox.knowledge.model import Change, Delete, Entity, Found, Join, Link, Merge, NotFound, Part, Patch, Put, Ref
from tinderbox.knowledge.ontology import Cell, EntityType, EnumValue, Ontology, Property, Relationship, Unfit
from tinderbox.knowledge.query import ParsedQuery, QueryParseError, QueryValidationError, parse_query_params
from tinderbox.knowledge.selection import Condition, Group, Order, Selection, compiled
from tinderbox.knowledge.sqlite import NotAStore, SqliteStore
from tinderbox.knowledge.store import AddLink, Candidate, DropEntity, DropLink, SetEntity, Store, Write

__all__ = [
    "AddLink", "Candidate", "Cell", "Change", "Condition", "Delete", "DoesNotFit", "DropEntity", "DropLink", "Entity", "EntityType", "EnumValue", "Found",
    "Group", "Join", "Knowledge", "KnowledgeBase", "Link", "Merge", "NoOntology", "NotAStore", "NotFound", "Ontology", "Order", "ParsedQuery", "Part", "Patch", "Property", "Put",
    "QueryParseError", "QueryValidationError", "Ref", "Relationship", "Selection", "SetEntity", "SqliteStore", "Store", "Unfit", "Write",
    "compiled", "fold", "parse_query_params", "trigrams",
]
