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
    Standalone component; depends only on Pydantic and imports no other Tinderbox
    component. Has no knowledge of logs, principals, protocols, or HTTP.

See ``docs/knowledge.md`` for rules, design decisions, and limits.
"""

from tinderbox.knowledge.base import DEFAULT_SILVER_TTL, Knowledge, KnowledgeBase, NoOntologyError, OntologyMigrationError, fold, trigrams
from tinderbox.knowledge.document import compile_document, export_document
from tinderbox.knowledge.model import (
    DEFAULT_SCOPE,
    TIER_RANK,
    AuthorityError,
    AuthorityTier,
    Change,
    Delete,
    Entity,
    EntityVersion,
    Grounding,
    Join,
    Link,
    Merge,
    NotFoundError,
    Part,
    Patch,
    Put,
    ReachableHit,
    RecordStatus,
    Ref,
    SearchHit,
    decode_grounding,
    encode_grounding,
    validate_scope,
)
from tinderbox.knowledge.ontology import (
    Cell,
    EntityType,
    EnumValue,
    Ontology,
    Property,
    Relationship,
    SchemaViolationError,
    TinderboxExtension,
    parse_duration,
)
from tinderbox.knowledge.query import ParsedQuery, QueryParseError, QueryValidationError, parse_query_params
from tinderbox.knowledge.selection import Condition, Group, Order, Selection, compile_query
from tinderbox.knowledge.sqlite import InvalidStoreError, SqliteStore
from tinderbox.knowledge.store import AddLink, Candidate, DropEntity, DropLink, SetEntity, Store, Write, bfs_reachable

__all__ = [
    "AddLink", "AuthorityError", "AuthorityTier", "Candidate", "Cell", "Change", "Condition", "DEFAULT_SCOPE", "DEFAULT_SILVER_TTL", "Delete", "DropEntity", "DropLink", "Entity", "EntityType", "EntityVersion", "EnumValue",
    "Grounding", "Group", "InvalidStoreError", "Join", "Knowledge", "KnowledgeBase", "Link", "Merge", "NoOntologyError", "NotFoundError", "Ontology", "OntologyMigrationError", "Order", "ParsedQuery", "Part", "Patch", "Property", "Put",
    "QueryParseError", "QueryValidationError", "ReachableHit", "RecordStatus", "Ref", "Relationship", "SchemaViolationError", "SearchHit", "Selection", "SetEntity", "SqliteStore", "Store", "TIER_RANK", "TinderboxExtension", "Write",
    "bfs_reachable", "compile_document", "compile_query", "decode_grounding", "encode_grounding", "export_document", "fold", "parse_duration", "parse_query_params", "trigrams", "validate_scope",
]
