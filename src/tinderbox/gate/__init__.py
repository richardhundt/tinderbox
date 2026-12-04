"""The gate: the scopes of each role.

    gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"])
    await gate.load(refund)                                  # the roles of a protocol

    await gate.grant("Refund/support", "Order:read")        # a role of a protocol, by its protocol's name
    await gate.grant("loader", "*:write")                    # a name outside any protocol
    scopes = await gate.scopes("Refund/support")
    scopes.allows("read", "Order")                           # True

A scope is ``noun:verb``: a noun that the gate was given, and ``read`` or
``write``.  A role is a role of a protocol.  The gate knows no principal:
who plays a role is settled before it, by an outer layer, which then asks
for the role's scopes.  It does not know what its scopes guard either:
``tinderbox.service`` puts it in front of a knowledge base.  It is not a
general system of access rules.

``GrantStore`` is the port of its store, and ``SqliteGrantStore`` the
first, in a file of its own.  ``docs/gate.md`` has the rules, the choices
and the limits.

This piece imports flint-lang, for the roles of a protocol.  It imports no
other piece.
"""

from tinderbox.gate.gate import GRANTS, Gate, UnknownNoun, UnknownRole
from tinderbox.gate.scopes import ANY, OWN, READ, VERBS, WRITE, NotAScope, Refused, Scope, Scopes
from tinderbox.gate.sqlite import NotAGrantStore, SqliteGrantStore
from tinderbox.gate.store import GrantStore

__all__ = [
    "ANY", "GRANTS", "Gate", "GrantStore", "NotAGrantStore", "NotAScope", "OWN", "READ", "Refused", "Scope", "Scopes", "SqliteGrantStore", "UnknownNoun",
    "UnknownRole", "VERBS", "WRITE",
]
