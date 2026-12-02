"""The port of a grant store: what a gate asks of the database under it.

A store keeps grants, each a role and a scope, both as text.  It does not
read either: which roles there are and what a scope means is the gate's.

A store is not a coroutine; a gate gives it a thread.  One store has one
database of its own, which no other piece opens.
"""

from __future__ import annotations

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

    def close(self) -> None: ...
