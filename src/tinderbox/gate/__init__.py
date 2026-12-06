"""Role-based scope authorization (`Gate`).

    gate = Gate(SqliteGrantStore.create("grants.sqlite"), nouns=["Order", "Customer"])
    await gate.load(refund)                                  # register protocol roles

    await gate.grant("Refund/support", "Order:read")         # protocol role (Protocol/role)
    await gate.grant("loader", "*:write")                    # deployment-defined role
    scopes = await gate.scopes("Refund/support")
    scopes.allows("read", "Order")                           # True

A scope has the form `noun:verb`, where `noun` is a registered noun (or `*`)
and `verb` is `read`, `write`, or `*`. `Gate` has no concept of principals—an
outer layer authenticates the caller and resolves their role before consulting
the gate. It is also agnostic to what its scopes protect (`tinderbox.service`
places it in front of a knowledge base) and is intentionally not a general
access-control engine.

`GrantStore` defines the storage protocol, with `SqliteGrantStore` as the
built-in SQLite backend. See `docs/gate.md` for rules, design choices, and
limits.

Layer boundary: standalone component. Imports `flint-lang` (for protocol role
definitions) and no other `tinderbox` component.
"""

from tinderbox.gate.gate import GRANTS, Gate, UnknownNounError, UnknownRoleError
from tinderbox.gate.scopes import ANY, OWN, READ, VERBS, WRITE, InvalidScopeError, PermissionDeniedError, Scope, Scopes
from tinderbox.gate.sqlite import InvalidGrantStoreError, SqliteGrantStore
from tinderbox.gate.store import GrantStore

__all__ = [
    "ANY", "GRANTS", "Gate", "GrantStore", "InvalidGrantStoreError", "InvalidScopeError", "OWN", "PermissionDeniedError", "READ", "Scope", "Scopes", "SqliteGrantStore",
    "UnknownNounError", "UnknownRoleError", "VERBS", "WRITE",
]
