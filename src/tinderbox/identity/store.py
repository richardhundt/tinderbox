"""The port of a principal store: the calls that an identity makes on the
database under it.

A store keeps two things, each as text: principals with the hash of
their key, and the roles that each principal may act in.  A store never
sees a key, does not keep any token, and does not interpret a role.

A store's methods are not coroutines, so an identity calls them in a
worker thread.  Each store has a database of its own, which no other
piece opens.
"""

from __future__ import annotations

from typing import Protocol


class PrincipalStore(Protocol):
    """The methods that every principal store provides.
    ``tests/identity/principal_rules.py`` has the rules that each
    implementation is tested against."""

    def put(self, name: str, key: str) -> None:
        """Store the principal *name* with *key*, the hash of its key.  When
        the principal already exists, replace its hash."""
        ...

    def key(self, name: str) -> str | None:
        """Return the hash of the key of *name*, or ``None`` when there is no
        such principal."""
        ...

    def remove(self, name: str) -> None:
        """Remove the principal and each of its roles."""
        ...

    def principals(self) -> list[str]:
        """Return the name of each principal, in order."""
        ...

    def bind(self, name: str, role: str) -> None:
        """Record that *name* may act as *role*.  Binding the same role again
        does not add a second binding."""
        ...

    def unbind(self, name: str, role: str) -> None:
        """Remove the record that *name* may act as *role*.  Removing a
        binding that does not exist is not an error."""
        ...

    def roles(self, name: str) -> list[str]:
        """Return the roles that *name* may act in, in order."""
        ...

    def close(self) -> None: ...
