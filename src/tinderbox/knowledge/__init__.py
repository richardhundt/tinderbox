"""The knowledge base: given an ontology, read and write entities and their
relationships.

    ontology = Ontology.model_validate({...})                 # the platform's shape
    knowledge = KnowledgeBase(ontology, SqliteStore.create("knowledge.sqlite"))

    await knowledge.put("Order", {"order_id": "O-1", "price": "89.90"})
    await knowledge.link(Ref(type="Order", id="O-1"), "placed_by", Ref(type="Customer", id="C-7"))
    await knowledge.get("Order", "O-1")
    await knowledge.find("Order", parse_query_params({"price": "gt.50", "order": "price.desc"}))
    await knowledge.neighbours(Ref(type="Order", id="O-1"), "placed_by")
    await knowledge.search("mueler")                          # by trigrams: a typo still finds

The store has three tables whatever the ontology says: no table for a
type, and no DDL from the ontology.  ``Store`` is its port, and
``SqliteStore`` the first store.  ``tinderbox.knowledge.api.create_app``
is the same over HTTP.

It knows no log, no principal and no protocol.  ``docs/knowledge.md`` has
the rules, the choices and the limits.

This piece imports Pydantic, and FastAPI in ``api``.  It imports no other
piece.
"""

from tinderbox.knowledge.base import Knowledge, KnowledgeBase, fold, trigrams
from tinderbox.knowledge.model import Change, Delete, Entity, Found, Join, Link, NotFound, Part, Patch, Put, Ref
from tinderbox.knowledge.ontology import Cell, EntityType, EnumValue, Ontology, Property, Relationship, Unfit
from tinderbox.knowledge.query import ParsedQuery, QueryParseError, QueryValidationError, parse_query_params
from tinderbox.knowledge.selection import Condition, Group, Order, Selection, compiled
from tinderbox.knowledge.sqlite import NotAStore, SqliteStore
from tinderbox.knowledge.store import AddLink, Candidate, DropEntity, DropLink, SetEntity, Store, Write

__all__ = [
    "AddLink", "Candidate", "Cell", "Change", "Condition", "Delete", "DropEntity", "DropLink", "Entity", "EntityType", "EnumValue", "Found", "Group",
    "Join", "Knowledge", "KnowledgeBase", "Link", "NotAStore", "NotFound", "Ontology", "Order", "ParsedQuery", "Part", "Patch", "Property", "Put",
    "QueryParseError", "QueryValidationError", "Ref", "Relationship", "Selection", "SetEntity", "SqliteStore", "Store", "Unfit", "Write",
    "compiled", "fold", "parse_query_params", "trigrams",
]
