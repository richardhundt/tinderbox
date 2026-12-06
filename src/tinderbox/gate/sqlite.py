"""A grant store in one SQLite file.

Two tables: ``grants``, each row a role and a scope, and ``roles``, each
row a protocol and one of its roles.

The file belongs to this store alone.  ``create`` marks the file as a
grant store, and ``open`` raises ``NotAGrantStore`` for a file that is not
marked.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Self

APPLICATION_ID = 0x544B4754
"""The SQLite ``application_id`` that marks a file as a Tinderbox grant
store ("TKGT")."""

FORM = 2
"""The form of the tables.  ``open`` raises ``NotAGrantStore`` for a file
of another form."""

_TABLES = (
    "CREATE TABLE grants (role TEXT NOT NULL, scope TEXT NOT NULL, PRIMARY KEY (role, scope)) WITHOUT ROWID",
    "CREATE TABLE roles (protocol TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY (protocol, role)) WITHOUT ROWID",
)


class NotAGrantStore(Exception):
    """Raised when the file is not a Tinderbox grant store, or when it has
    another form."""


class SqliteGrantStore:
    """A grant store in the SQLite file at a path.  ``create`` creates the
    file, and ``open`` opens a file that ``create`` created."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._lock = threading.RLock()

    @classmethod
    def create(cls, path: str | Path) -> Self:
        where = Path(path)
        if where.exists():
            raise FileExistsError(f"{where} is there already")
        connection = cls._connect(where)
        connection.execute("PRAGMA journal_mode = WAL")
        with connection:
            for statement in _TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {FORM}")
        return cls(connection)

    @classmethod
    def open(cls, path: str | Path) -> Self:
        where = Path(path)
        if not where.is_file():
            raise FileNotFoundError(f"{where} is not there")
        connection = cls._connect(where)
        try:
            (application,) = connection.execute("PRAGMA application_id").fetchone()
            (form,) = connection.execute("PRAGMA user_version").fetchone()
        except sqlite3.DatabaseError as error:
            connection.close()
            raise NotAGrantStore(f"{where} is not a database: {error}") from error
        if application != APPLICATION_ID or form != FORM:
            connection.close()
            raise NotAGrantStore(f"{where} is not a grant store of form {FORM}")
        return cls(connection)

    @staticmethod
    def _connect(where: Path) -> sqlite3.Connection:
        # One connection, for any thread; the lock keeps one call at a time.
        return sqlite3.connect(where, check_same_thread=False)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    def grant(self, role: str, scope: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("INSERT OR IGNORE INTO grants VALUES (?, ?)", (role, scope))

    def revoke(self, role: str, scope: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("DELETE FROM grants WHERE role = ? AND scope = ?", (role, scope))

    def scopes(self, role: str) -> list[str]:
        with self._lock:
            return [scope for (scope,) in self._connection.execute("SELECT scope FROM grants WHERE role = ? ORDER BY scope", (role,))]

    def grants(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(role, scope) for role, scope in self._connection.execute("SELECT role, scope FROM grants ORDER BY role, scope")]

    def learn(self, protocol: str, roles: Sequence[str]) -> None:
        with self._lock, self._connection as connection:
            connection.executemany("INSERT OR IGNORE INTO roles VALUES (?, ?)", [(protocol, role) for role in roles])

    def forget(self, protocol: str) -> None:
        with self._lock, self._connection as connection:
            connection.execute("DELETE FROM roles WHERE protocol = ?", (protocol,))

    def roles(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(protocol, role) for protocol, role in self._connection.execute("SELECT protocol, role FROM roles ORDER BY protocol, role")]
