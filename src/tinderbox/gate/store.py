"""Storage protocol (`GrantStore`) for `Gate`.

Persists `(role, scope)` grant pairs and `(protocol, role)` declarations as
opaque strings; role and scope semantics belong to `Gate`. All methods are
synchronous and invoked by `Gate` off the event loop in a worker thread
(`asyncio.to_thread`). Each store owns an exclusive database file that no other
component opens.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class GrantStore(Protocol):
    """Persistence protocol for a gate's grants and loaded protocol roles.

    Implementations must satisfy the contract suite in
    `tests/gate/grant_rules.py`.
    """

    def grant(self, role: str, scope: str) -> None:
        """Persist a grant for `role` and `scope` (idempotent)."""
        ...

    def revoke(self, role: str, scope: str) -> None:
        """Delete the grant for `role` and `scope`; a no-op if absent."""
        ...

    def scopes(self, role: str) -> list[str]:
        """Return all scope strings granted to `role`, sorted lexicographically."""
        ...

    def grants(self) -> list[tuple[str, str]]:
        """Return all `(role, scope)` pairs, sorted by role then scope."""
        ...

    def learn(self, protocol: str, roles: Sequence[str]) -> None:
        """Add `roles` to the known roles for `protocol` (additive)."""
        ...

    def forget(self, protocol: str) -> None:
        """Delete all known roles for `protocol`; existing grants remain untouched."""
        ...

    def roles(self) -> list[tuple[str, str]]:
        """Return all `(protocol, role)` pairs, sorted by protocol then role."""
        ...

    def close(self) -> None: ...
