"""The port of a principal store: what an identity asks of the database
under it.

A store keeps two things, each as text: principals with the hash of
their key, and which roles each may act in.  It never sees a key, it keeps
no token, and it does not read a role.

A store is not a coroutine; an identity gives it a thread.  One store has
one database of its own, which no other piece opens.
"""

from __future__ import annotations

from typing import Protocol


class PrincipalStore(Protocol):
    """What every principal store does.  ``tests/identity/principal_rules.py``
    has the rules that each implementation is held to."""

    def put(self, name: str, key: str) -> None:
        """Keep the principal *name* with the hash *key* of its key, or
        replace the hash of one that is there."""
        ...

    def key(self, name: str) -> str | None:
        """The hash of the key of *name*, or ``None`` when there is no such
        principal."""
        ...

    def remove(self, name: str) -> None:
        """Remove the principal, with each of its roles."""
        ...

    def principals(self) -> list[str]:
        """The name of each principal, in order."""
        ...

    def bind(self, name: str, role: str) -> None:
        """Keep that *name* may act as *role*.  The same again is one."""
        ...

    def unbind(self, name: str, role: str) -> None:
        """Remove that.  What is not there is no error."""
        ...

    def roles(self, name: str) -> list[str]:
        """The roles that *name* may act in, in order."""
        ...

    def close(self) -> None: ...
