"""The gate: the scopes of each role.

    gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"])
    await gate.load(refund)                                  # the roles of a protocol

    await gate.grant("Refund/support", "Order:read")        # a role of a protocol, by its protocol's name
    await gate.grant("loader", "*:write")                    # a name outside any protocol
    scopes = await gate.scopes("Refund/support")
    scopes.allows("read", "Order")                           # True

A scope is ``noun:verb``: a noun that the gate was given, and ``read`` or
``write``.  A role is a role of a protocol.  The gate does not know a
principal: an outer layer decides who plays a role before the gate is
involved, and then asks the gate for the role's scopes.  The gate does not
know what its scopes guard either: ``tinderbox.service`` puts it in front
of a knowledge base.  It is not a general system of access rules.

``GrantStore`` is the port of the gate's store, and ``SqliteGrantStore`` is
the first store, in a file of its own.  ``docs/gate.md`` has the rules, the
choices and the limits.

This piece imports flint-lang, for the roles of a protocol.  It does not
import any other piece.
"""

from tinderbox.gate.gate import GRANTS, Gate, UnknownNoun, UnknownRole
from tinderbox.gate.scopes import ANY, OWN, READ, VERBS, WRITE, NotAScope, Refused, Scope, Scopes
from tinderbox.gate.sqlite import NotAGrantStore, SqliteGrantStore
from tinderbox.gate.store import GrantStore

__all__ = [
    "ANY", "GRANTS", "Gate", "GrantStore", "NotAGrantStore", "NotAScope", "OWN", "READ", "Refused", "Scope", "Scopes", "SqliteGrantStore", "UnknownNoun",
    "UnknownRole", "VERBS", "WRITE",
]
