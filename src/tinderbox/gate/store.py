"""The port of a grant store: the calls that a gate makes on the database
under it.

A store keeps grants, each a role and a scope, both as text.  It also
keeps the roles of the protocols that the gate has loaded, each under the
name of its protocol.  The store does not read any of it: the gate decides
what a role is and what a scope means.

A store's methods are not coroutines; the gate calls each one in a thread.
Each store has its own database, and no other piece opens that database.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class GrantStore(Protocol):
    """The methods that every grant store implements.
    ``tests/gate/grant_rules.py`` has the rules that each implementation
    must pass."""

    def grant(self, role: str, scope: str) -> None:
        """Keep the grant.  Keeping a grant that is kept already does not
        change it."""
        ...

    def revoke(self, role: str, scope: str) -> None:
        """Remove the grant.  Removing a grant that is not kept is not an
        error."""
        ...

    def scopes(self, role: str) -> list[str]:
        """Return the scopes granted to *role*, sorted by their text."""
        ...

    def grants(self) -> list[tuple[str, str]]:
        """Return each grant, as a role and a scope, in order."""
        ...

    def learn(self, protocol: str, roles: Sequence[str]) -> None:
        """Keep *roles* as roles of *protocol*, in addition to the roles
        that the store keeps for it already."""
        ...

    def forget(self, protocol: str) -> None:
        """Remove each role of *protocol*.  The grants to those roles
        stay."""
        ...

    def roles(self) -> list[tuple[str, str]]:
        """Return each role that is kept, as a protocol and a role, in
        order."""
        ...

    def close(self) -> None: ...
