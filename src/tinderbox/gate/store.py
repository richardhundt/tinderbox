"""The port of a grant store: what a gate asks of the database under it.

A store keeps grants, each a role and a scope, both as text, and the
roles of the protocols that the gate has loaded, each by the name of its
protocol.  It does not read any of it: what a role is and what a scope
means is the gate's.

A store is not a coroutine; a gate gives it a thread.  One store has one
database of its own, which no other piece opens.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class GrantStore(Protocol):
    """What every grant store does.  ``tests/gate/grant_rules.py`` has the
    rules that each implementation is held to."""

    def grant(self, role: str, scope: str) -> None:
        """Keep the grant.  One that is kept already stays as it is."""
        ...

    def revoke(self, role: str, scope: str) -> None:
        """Remove the grant.  One that is not kept is no error."""
        ...

    def scopes(self, role: str) -> list[str]:
        """The scopes granted to *role*, in the order of their text."""
        ...

    def grants(self) -> list[tuple[str, str]]:
        """Each grant, a role and a scope, in order."""
        ...

    def learn(self, protocol: str, roles: Sequence[str]) -> None:
        """Keep *roles* as roles of *protocol*, beside the ones that it
        has."""
        ...

    def forget(self, protocol: str) -> None:
        """Remove each role of *protocol*.  Its grants stay."""
        ...

    def roles(self) -> list[tuple[str, str]]:
        """Each role that is kept, a protocol and a role, in order."""
        ...

    def close(self) -> None: ...
