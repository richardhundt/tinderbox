"""The gate: what a role may read and write in the knowledge base.

    gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"], protocols=[refund])

    await gate.grant("Refund/support", "Order:read")        # a role of a protocol, by its protocol's name
    await gate.grant("loader", "*:write")                    # a name outside any protocol
    scopes = await gate.scopes("Refund/support")

    seen = Gated(knowledge, scopes)                          # the same methods as the knowledge base
    await seen.get("Order", "O-1")
    await seen.put("Order", {...})                           # Refused, a PermissionError

A scope is ``noun:verb``: a type of the ontology, and ``read`` or
``write``.  A role is a role of a protocol.  The gate knows no principal:
who plays a role is settled before it, by an outer layer, which then asks
for the role's scopes.  It is not a general system of access rules; for
one of those, hand ``Gated`` the scopes that it gives.

``GrantStore`` is the port of its store, and ``SqliteGrantStore`` the
first, in a file of its own.  ``docs/gate.md`` has the rules, the choices
and the limits.

This piece imports flint-lang, for the roles of a protocol.  It imports no
other piece: ``Gated`` is coupled to a knowledge base by the form of its
data alone.
"""

from tinderbox.gate.gate import Gate, UnknownNoun, UnknownRole
from tinderbox.gate.scopes import ANY, READ, VERBS, WRITE, NotAScope, Scope, Scopes
from tinderbox.gate.sqlite import NotAGrantStore, SqliteGrantStore
from tinderbox.gate.store import GrantStore
from tinderbox.gate.view import Behind, Gated, Refused

__all__ = [
    "ANY", "Behind", "Gate", "Gated", "GrantStore", "NotAGrantStore", "NotAScope", "READ", "Refused", "Scope", "Scopes", "SqliteGrantStore",
    "UnknownNoun", "UnknownRole", "VERBS", "WRITE",
]
