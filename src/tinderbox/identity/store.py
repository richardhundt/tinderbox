"""Storage protocol (`PrincipalStore`) for `Identity`.

Persists principal key hashes and role bindings as strings. The store never
sees plaintext keys, stores no tokens, and treats roles as opaque strings. All
methods are synchronous and invoked by `Identity` off the event loop in a
worker thread (`asyncio.to_thread`). Each store owns an exclusive database file
that no other component opens.
"""

from __future__ import annotations

from typing import Protocol


class PrincipalStore(Protocol):
    """Persistence protocol for principals, key hashes, and role bindings.

    Implementations must satisfy the contract suite in
    `tests/identity/principal_rules.py`.
    """

    def put(self, name: str, key: str) -> None:
        """Store `name` with its key hash `key`, replacing the hash if `name` already exists."""
        ...

    def key(self, name: str) -> str | None:
        """Return the stored key hash for `name`, or `None` if `name` does not exist."""
        ...

    def remove(self, name: str) -> None:
        """Delete principal `name` and all of its role bindings."""
        ...

    def principals(self) -> list[str]:
        """Return all principal names, sorted lexicographically."""
        ...

    def bind(self, name: str, role: str) -> None:
        """Bind `name` to `role` (idempotent)."""
        ...

    def unbind(self, name: str, role: str) -> None:
        """Remove `role` from `name`; a no-op if the binding does not exist."""
        ...

    def roles(self, name: str) -> list[str]:
        """Return all roles bound to `name`, sorted lexicographically."""
        ...

    def close(self) -> None: ...
